"""The Media Bin's picture grid, its preview header and the switch between the list and the grid (UI_GAP rows 23, 24).

    MediaTile         what the grid and the header show of one media item (made by the window when it fills the list)
    MediaBinGrid      big thumbnails from the thumbnail cache, with a duration badge and a label badge
    MediaInfoHeader   the selected item's thumbnail, name, one line of facts, its colour space, "1 of 60 selected"
    MediaBinBrowser   the header, the list / grid buttons, the columns button, the Colour button (plan v2 C20:
                      the input colour space of the selected media, colour_management.py), the size slider and the
                      two views

The list (media_bin_view.MediaBinTable) stays the one place the window reads the selection from: choosing pictures in
the grid selects the same rows in the list, and the list's selection is shown in the grid. Row N of the list is
tile N of the grid; a row the search or the bin hides is hidden in the grid too. Skimming a clip by moving the mouse
over its picture is not built yet (a strip of frames per item is needed first).
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from functools import lru_cache
import html

from PySide6.QtCore import QItemSelection, QItemSelectionModel, QPoint, QRect, QSize, Qt, Signal
from PySide6.QtGui import QActionGroup, QColor, QFont, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QHBoxLayout, QLabel, QListView, QListWidget, QListWidgetItem,
                               QMenu, QSizePolicy, QSlider, QStackedWidget, QStyle, QStyledItemDelegate, QVBoxLayout,
                               QWidget)

import colour_management
import ui_icons
from media_bin_view import LocalFileDrops, selection_text
from ui_kit import SPACE, IconButton, caption
from ui_theme import color

TILE_ROLE = Qt.ItemDataRole.UserRole + 1
TILE_MIN, TILE_MAX, TILE_DEFAULT = 64, 256, 128     # A picture's width in the grid (the slider's range).
TYPE_ICONS = {"Video": "film", "Audio": "audio-lines", "Image": "image"}
NAME_TOKENS = {"": "text.primary", "missing": "state.danger", "held": "state.warning", "blocked": "state.danger"}
COLOUR_TIP = ("Colour…: choose the colour space of the selected video or picture. Use it for footage filmed in a "
              "camera log (S-Log3, V-Log, Apple Log, D-Log ...), which looks flat and grey, or for another HDR look. "
              "Normal video needs nothing.")


@dataclass(frozen=True)
class MediaTile:
    source_id: str
    name: str
    media_type: str
    duration: str = ""        # The badge's text ("" for a still picture).
    label_color: str = ""     # The label's colour (data: project.MEDIA_LABELS), "" for none.
    thumbnail: str = ""       # A cached JPEG (thumbnails.py), "" until it is made or for sound.
    state: str = ""           # "", "missing", "held" or "blocked".
    tooltip: str = ""
    summary: str = ""         # The header's line: "1920x1080 · 25 fps · 4:12 · used 3 times".


@lru_cache(maxsize=512)
def thumbnail_pixmap(path: str) -> QPixmap:
    """A cached thumbnail file as a picture, read from disk once (a new file version has a new path)."""
    return QPixmap(path) if path else QPixmap()


class _TileDelegate(QStyledItemDelegate):
    """Paints one tile: the picture (or the kind's icon), the duration and label badges, the name under it."""

    def __init__(self, grid: MediaBinGrid):
        super().__init__(grid)
        self.grid = grid

    def sizeHint(self, option, index) -> QSize:  # noqa: N802 - Qt's name
        return self.grid.tile_size()

    def paint(self, painter: QPainter, option, index) -> None:
        tile = index.data(TILE_ROLE)
        if not isinstance(tile, MediaTile):
            return
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        card = option.rect.adjusted(2, 2, -2, -2)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        if selected:
            painter.setPen(QPen(color("accent.line"), 2))
            painter.setBrush(color("accent", 80))
            painter.drawRoundedRect(card, 6, 6)
        elif option.state & QStyle.StateFlag.State_MouseOver:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(color("surface.raised"))
            painter.drawRoundedRect(card, 6, 6)
        width = self.grid.tile_width
        picture = QRect(card.x() + SPACE[0], card.y() + SPACE[0], card.width() - 2 * SPACE[0], width * 9 // 16)
        painter.setPen(QPen(color("state.danger"), 1) if tile.state == "missing" else Qt.PenStyle.NoPen)
        painter.setBrush(color("surface.sunken"))
        painter.drawRoundedRect(picture, 4, 4)
        image = thumbnail_pixmap(tile.thumbnail)
        if not image.isNull():
            scaled = image.scaled(picture.size(), Qt.AspectRatioMode.KeepAspectRatio,
                                  Qt.TransformationMode.SmoothTransformation)
            painter.drawPixmap(picture.x() + (picture.width() - scaled.width()) // 2,
                               picture.y() + (picture.height() - scaled.height()) // 2, scaled)
        else:
            size = max(16, min(40, picture.height() // 2))
            drawing = ui_icons.pixmap(TYPE_ICONS.get(tile.media_type, "file-play"), "text.faint", size,
                                      painter.device().devicePixelRatioF())
            painter.drawPixmap(picture.x() + (picture.width() - size) // 2,
                               picture.y() + (picture.height() - size) // 2, drawing)
        small = QFont(option.font)
        small.setPointSizeF(max(6.5, option.font.pointSizeF() - 1.5))
        painter.setFont(small)
        metrics = painter.fontMetrics()
        if tile.duration:
            badge = metrics.boundingRect(tile.duration).adjusted(-SPACE[0], -1, SPACE[0], 1)
            badge.moveBottomRight(picture.bottomRight() - QPoint(SPACE[0], SPACE[0]))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(color("surface.sunken", 210))
            painter.drawRoundedRect(badge, 3, 3)
            painter.setPen(color("text.primary"))
            painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, tile.duration)
        if tile.label_color:
            dot = QRect(picture.x() + SPACE[0], picture.y() + SPACE[0], 10, 10)
            painter.setPen(QPen(color("line.strong"), 1))
            painter.setBrush(QColor(tile.label_color))   # The label's colour is data, not a theme colour.
            painter.drawEllipse(dot)
        painter.setFont(option.font)
        painter.setPen(color(NAME_TOKENS.get(tile.state, "text.primary")))
        text = QRect(card.x() + SPACE[0], picture.bottom() + SPACE[0], card.width() - 2 * SPACE[0],
                     painter.fontMetrics().height())
        painter.drawText(text, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                         painter.fontMetrics().elidedText(tile.name, Qt.TextElideMode.ElideMiddle, text.width()))
        painter.restore()


class MediaBinGrid(LocalFileDrops, QListWidget):
    """The media as big pictures. Drops of local files import them; dragging pictures to the timeline places them."""

    filesDropped = Signal(list)
    feedbackRequested = Signal(str)
    EMPTY_HINT = "No media yet.\nClick Import Media… (Ctrl+I)\nor drag video, audio and image files here."

    def __init__(self, parent=None):
        super().__init__(parent)
        self.tile_width = TILE_DEFAULT
        self.setViewMode(QListView.ViewMode.IconMode)
        self.setMovement(QListView.Movement.Static)
        self.setResizeMode(QListView.ResizeMode.Adjust)
        self.setUniformItemSizes(True)
        self.setSpacing(0)
        self.setMouseTracking(True)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setAcceptDrops(True)
        self.viewport().setAcceptDrops(True)
        self.setDragEnabled(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)
        self.setDefaultDropAction(Qt.DropAction.CopyAction)
        self.setDropIndicatorShown(False)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setItemDelegate(_TileDelegate(self))
        self.setAccessibleName("Media Bin as pictures")
        self.setAccessibleDescription("Drop local files here to import. Drag pictures onto a timeline track.")
        self.set_tile_width(TILE_DEFAULT)

    def tile_size(self) -> QSize:
        return QSize(self.tile_width + 2 * SPACE[0] + 4,
                     self.tile_width * 9 // 16 + self.fontMetrics().height() + 3 * SPACE[0] + 4)

    def set_tile_width(self, width: int) -> None:
        self.tile_width = max(TILE_MIN, min(TILE_MAX, int(width)))
        size = self.tile_size()
        self.setIconSize(QSize(self.tile_width, self.tile_width * 9 // 16))
        self.setGridSize(QSize(size.width() + SPACE[0], size.height() + SPACE[0]))
        self.doItemsLayout()

    def set_tiles(self, tiles) -> None:
        self.clear()
        for tile in tiles:
            item = QListWidgetItem(tile.name)
            item.setData(Qt.ItemDataRole.UserRole, tile.source_id)
            item.setData(TILE_ROLE, tile)
            item.setToolTip(tile.tooltip)
            item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsDragEnabled)
            self.addItem(item)

    def tile(self, row: int) -> MediaTile | None:
        item = self.item(row)
        return item.data(TILE_ROLE) if item else None

    def selected_source_ids(self) -> list[str]:
        rows = sorted(self.row(item) for item in self.selectedItems())
        return list(dict.fromkeys(self.item(row).data(Qt.ItemDataRole.UserRole) for row in rows))

    def paintEvent(self, event) -> None:  # noqa: N802
        super().paintEvent(event)
        if self.count() == 0:
            painter = QPainter(self.viewport())
            painter.setPen(color("text.faint"))
            painter.drawText(self.viewport().rect().adjusted(12, 12, -12, -12),
                             Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, self.EMPTY_HINT)
            painter.end()


class MediaInfoHeader(QWidget):
    """Above the list: the selected item's picture, its name, one line of facts and how many are selected."""

    THUMB = QSize(96, 54)

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACE[1])
        self.picture = QLabel()
        self.picture.setFixedSize(self.THUMB)
        self.picture.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.picture.setAccessibleName("Selected media picture")
        layout.addWidget(self.picture)
        text = QVBoxLayout()
        text.setSpacing(0)
        self.name = QLabel()
        self.name.setTextFormat(Qt.TextFormat.PlainText)
        self.info = caption()
        self.colour = caption()   # The colour space (colour_management.describe) and its warning; hidden if none.
        self.colour.setAccessibleName("Colour space of the selected media")
        self.count = caption()
        for label in (self.name, self.info, self.colour, self.count):
            # A long name or line never makes the panel wider (the tooltip has the whole name).
            label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            text.addWidget(label)
        text.addStretch(1)
        layout.addLayout(text, 1)
        self.show_tile(None, "No media yet")
        self.show_colour("", "")

    def show_colour(self, description: str, warning: str) -> None:
        """The colour line: the colour space in words, and the warning (in the warning colour) when it cannot be
        honoured. Both empty: the line is hidden (sound, no selection)."""
        self.colour_text = f"{description} {warning}".strip()
        # Rich text: the caption role's style sheet colour would hide a palette colour; a span in the token wins.
        self.colour.setTextFormat(Qt.TextFormat.RichText)
        parts = [html.escape(description)] if description else []
        if warning:
            parts.append(f'<span style="color:{color("state.warning").name()}">{html.escape(warning)}</span>')
        self.colour.setText(" ".join(parts))
        self.colour.setToolTip(self.colour_text)
        self.colour.setVisible(bool(self.colour_text))

    def show_tile(self, tile: MediaTile | None, count: str) -> None:
        self.count.setText(count)
        if tile is None:
            self.name.setText("No media selected")
            self.info.setText("Select media to see its size, frame rate, length and how often it is used.")
            self.picture.setPixmap(ui_icons.pixmap("file-play", "text.faint", 24, self.devicePixelRatioF()))
            return
        self.name.setText(tile.name)
        self.name.setToolTip(tile.tooltip)
        self.info.setText(tile.summary)
        image = thumbnail_pixmap(tile.thumbnail)
        if image.isNull():
            self.picture.setPixmap(ui_icons.pixmap(TYPE_ICONS.get(tile.media_type, "file-play"), "text.faint", 24,
                                                   self.devicePixelRatioF()))
        else:
            self.picture.setPixmap(image.scaled(self.THUMB, Qt.AspectRatioMode.KeepAspectRatio,
                                                Qt.TransformationMode.SmoothTransformation))


class MediaBinBrowser(QWidget):
    """The header, the view buttons and the two views of the Media Bin. ``activated``: a picture was double-clicked
    (the window does what a double-click in the list does)."""

    activated = Signal()

    def __init__(self, table, parent=None):
        super().__init__(parent)
        self.table = table
        self.view_mode = "list"
        self._tiles: tuple[MediaTile, ...] = ()
        self._syncing = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACE[0])
        self.header = MediaInfoHeader()
        layout.addWidget(self.header)
        tools = QHBoxLayout()
        tools.setSpacing(SPACE[0])
        self.list_button = IconButton("list", "Show the media as a list with columns.", checkable=True)
        self.grid_button = IconButton("layout-grid", "Show the media as big pictures.", checkable=True)
        self.columns_button = IconButton("columns-2", "Choose the columns the list shows (or right-click a column "
                                                      "title). Click a title to sort.")
        self.colour_button = IconButton("palette", COLOUR_TIP)
        self.list_button.setChecked(True)
        self.list_button.clicked.connect(lambda: self.set_view_mode("list"))
        self.grid_button.clicked.connect(lambda: self.set_view_mode("grid"))
        self.columns_button.clicked.connect(self._show_column_menu)
        self.colour_button.clicked.connect(self._show_colour_menu)
        for button in (self.list_button, self.grid_button, self.columns_button, self.colour_button):
            tools.addWidget(button)
        tools.addStretch(1)
        self.size_slider = QSlider(Qt.Orientation.Horizontal)
        self.size_slider.setRange(TILE_MIN, TILE_MAX)
        self.size_slider.setSingleStep(16)
        self.size_slider.setPageStep(32)
        self.size_slider.setValue(TILE_DEFAULT)
        self.size_slider.setMaximumWidth(120)
        self.size_slider.setAccessibleName("Picture size")
        self.size_slider.setToolTip("Make the pictures bigger or smaller.")
        tools.addWidget(self.size_slider)
        layout.addLayout(tools)
        self.grid = MediaBinGrid()
        self.size_slider.valueChanged.connect(self.grid.set_tile_width)
        self.views = QStackedWidget()
        self.views.addWidget(table)
        self.views.addWidget(self.grid)
        layout.addWidget(self.views, 1)
        self.grid.filesDropped.connect(table.filesDropped.emit)
        self.grid.feedbackRequested.connect(table.feedbackRequested.emit)
        self.grid.itemSelectionChanged.connect(self._grid_selection_changed)
        self.grid.itemDoubleClicked.connect(lambda _item: self.activated.emit())
        table.itemSelectionChanged.connect(self._table_selection_changed)
        self.set_view_mode("list")

    # ----- the views -----

    def set_view_mode(self, mode: str) -> None:
        self.view_mode = "grid" if mode == "grid" else "list"
        grid = self.view_mode == "grid"
        self.views.setCurrentWidget(self.grid if grid else self.table)
        self.list_button.setChecked(not grid)
        self.grid_button.setChecked(grid)
        self.size_slider.setVisible(grid)
        self.columns_button.setVisible(not grid)
        if grid and self.grid.selectedItems():
            self.grid.scrollToItem(self.grid.selectedItems()[0])

    def _show_column_menu(self) -> None:
        menu = self.table.column_menu(self)
        menu.exec(self.columns_button.mapToGlobal(self.columns_button.rect().bottomLeft()))

    # ----- the colour space of the selected media (plan v2 C20) -----

    def _owner(self):
        """The window that holds the project (the first parent with an ``editor``), or None (a test's lone bin)."""
        widget = self.parentWidget()
        while widget is not None:
            if hasattr(getattr(widget, "editor", None), "project"):
                return widget
            widget = widget.parentWidget()
        return None

    def colour_sources(self) -> list:
        """The selected media that have a colour space (videos and pictures)."""
        owner = self._owner()
        if owner is None:
            return []
        sources = []
        for source_id in self.table.selected_source_ids():
            try:
                source = owner.editor.project.source(source_id)
            except (KeyError, ValueError):
                continue
            if source.media_type in ("Video", "Image") and source.has_video:
                sources.append(source)
        return sources

    def colour_menu(self) -> QMenu:
        """"Detect from the file" and every input colour space; the selected media's choice is checked."""
        menu = QMenu(self)
        menu.setToolTipsVisible(True)
        sources = self.colour_sources()
        chosen = {source.color_input for source in sources}
        group = QActionGroup(menu)
        for index, key in enumerate(colour_management.COLOR_INPUTS):
            if index in (1, 3, 8):  # Normal | wide colour and HDR | camera logs.
                menu.addSeparator()
            action = menu.addAction(colour_management.name(key))
            action.setData(key)
            action.setCheckable(True)
            action.setChecked(chosen == {key})
            action.setEnabled(bool(sources))
            group.addAction(action)
            action.triggered.connect(lambda _on=False, key=key: self.set_colour(key))
        if not sources:
            menu.addSeparator()
            menu.addAction("Select a video or a picture first.").setEnabled(False)
        return menu

    def _show_colour_menu(self) -> None:
        self.colour_menu().exec(self.colour_button.mapToGlobal(self.colour_button.rect().bottomLeft()))

    def set_colour(self, key: str) -> bool:
        """Give the selected videos and pictures this input colour space (one undo, command source.color_input)."""
        owner, ids = self._owner(), [source.id for source in self.colour_sources()]
        if owner is None or not ids:
            return False

        def change():
            owner.editor.set_source_color_input(ids, key)
        if hasattr(owner, "_edit"):  # The window shows a refusal and refreshes the views.
            done = owner._edit(change)
        else:
            change()
            done = True
        self.update_header()
        return done

    # ----- what the window calls -----

    def set_tiles(self, tiles) -> None:
        """After the window filled the list: one tile per row, in the list's order."""
        tiles = tuple(tiles)
        if tiles != self._tiles:
            self._tiles = tiles
            self.grid.blockSignals(True)
            self.grid.set_tiles(tiles)
            self.grid.blockSignals(False)
        self.sync_hidden()
        self._mirror_selection()

    def set_thumbnail(self, source_id: str, path: str) -> None:
        """A thumbnail finished in the background: the grid and the header show it."""
        tiles = list(self._tiles)
        for row, tile in enumerate(tiles):
            if tile.source_id == source_id:
                tiles[row] = replace(tile, thumbnail=str(path))
                item = self.grid.item(row)
                if item is not None:
                    item.setData(TILE_ROLE, tiles[row])
        self._tiles = tuple(tiles)
        self.update_header()

    def sync_hidden(self) -> None:
        """Hide the pictures whose rows the search or the bin hides."""
        if self.grid.count() == self.table.rowCount():
            for row in range(self.grid.count()):
                self.grid.item(row).setHidden(self.table.isRowHidden(row))
        self.update_header()

    def update_header(self) -> None:
        ids = self.table.selected_source_ids()
        tile = next((tile for tile in self._tiles if ids and tile.source_id == ids[0]), None)
        rows = self.table.rowCount()
        shown = sum(1 for row in range(rows) if not self.table.isRowHidden(row))
        self.header.show_tile(tile, selection_text(len(ids), shown, rows))
        sources = self.colour_sources()
        self.colour_button.setEnabled(bool(sources))
        if sources and tile is not None and sources[0].id == tile.source_id:
            self.header.show_colour(colour_management.describe(sources[0]), colour_management.warning(sources[0]))
        else:
            self.header.show_colour("", "")

    # ----- keeping the two selections the same -----

    def _mirror_selection(self) -> None:
        ids = set(self.table.selected_source_ids())
        model = self.grid.model()
        selection = QItemSelection()
        for row in range(self.grid.count()):
            if self.grid.item(row).data(Qt.ItemDataRole.UserRole) in ids:
                selection.select(model.index(row, 0), model.index(row, 0))
        self.grid.blockSignals(True)
        try:
            self.grid.selectionModel().select(selection, QItemSelectionModel.SelectionFlag.ClearAndSelect)
        finally:
            self.grid.blockSignals(False)
        self.grid.viewport().update()
        self.update_header()

    def _table_selection_changed(self) -> None:
        if self._syncing:
            self.update_header()
        else:
            self._mirror_selection()

    def _grid_selection_changed(self) -> None:
        ids = set(self.grid.selected_source_ids())
        model = self.table.model()
        selection = QItemSelection()
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            if item is not None and item.data(Qt.ItemDataRole.UserRole) in ids:
                selection.select(model.index(row, 0), model.index(row, model.columnCount() - 1))
        self._syncing = True
        try:
            self.table.selectionModel().select(selection, QItemSelectionModel.SelectionFlag.ClearAndSelect
                                               | QItemSelectionModel.SelectionFlag.Rows)
            if not selection.isEmpty():
                self.table.selectionModel().setCurrentIndex(selection.indexes()[0],
                                                            QItemSelectionModel.SelectionFlag.NoUpdate)
        finally:
            self._syncing = False
        self.update_header()


__all__ = ["MediaBinBrowser", "MediaBinGrid", "MediaInfoHeader", "MediaTile", "TILE_DEFAULT", "TILE_MAX", "TILE_MIN",
           "thumbnail_pixmap"]
