"""Read-only Media Bin with local-file drops and source-ID drags.

The list (MediaBinTable) has a column for each field of a media item (COLUMNS); the owner picks which ones show from
a menu (the columns button or a right-click on the column titles) and sorts by clicking a column title: once A to Z,
twice Z to A, a third time back to import order. The choice lasts while the window is open.
"""

from collections import Counter
import json

from PySide6.QtCore import QMimeData, Qt, Signal
from PySide6.QtGui import QDrag
from PySide6.QtWidgets import QAbstractItemView, QHeaderView, QMenu, QTableWidget


MEDIA_SOURCE_MIME = "application/x-cutroom-source-ids"
MAX_DRAG_BYTES = 1024 * 1024
MAX_DRAG_SOURCES = 1000

# (key, column title). The order is the column order; Name and Type stay the first two columns.
COLUMNS = (("name", "Name"), ("type", "Type"), ("duration", "Duration"), ("fps", "Frame rate"),
           ("size", "Size"), ("inout", "In / Out"), ("label", "Label"), ("bin", "Bin"), ("used", "Used"))
COLUMN_KEYS = tuple(key for key, _title in COLUMNS)
DEFAULT_COLUMNS = ("name", "type", "duration")


def source_ids_mime(source_ids: list[str]) -> QMimeData:
    """Encode references only; dragging never copies or edits source media."""
    mime = QMimeData()
    ids = list(dict.fromkeys(source_ids))
    if ids:
        mime.setData(MEDIA_SOURCE_MIME, json.dumps(ids).encode("utf-8"))
    return mime


def parse_source_ids(mime: QMimeData) -> list[str]:
    if not mime.hasFormat(MEDIA_SOURCE_MIME):
        return []
    raw = bytes(mime.data(MEDIA_SOURCE_MIME))
    if len(raw) > MAX_DRAG_BYTES:
        return []
    try:
        values = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeError):
        return []
    if (
        not isinstance(values, list)
        or not values
        or len(values) > MAX_DRAG_SOURCES
        or any(not isinstance(value, str) or not value or len(value) > 128 for value in values)
    ):
        return []
    return list(dict.fromkeys(values))


def local_drop_paths(mime: QMimeData) -> list[str]:
    """Accept file URLs from Explorer; remote URLs never become local paths."""
    if not mime.hasUrls():
        return []
    urls = mime.urls()
    if not urls or len(urls) > MAX_DRAG_SOURCES or any(not url.isLocalFile() for url in urls):
        return []
    return list(dict.fromkeys(url.toLocalFile() for url in urls if url.toLocalFile()))


# ----- what a column shows -----

def used_counts(project) -> Counter:
    """How many clips use each media item, in every sequence of the project (the open one and the others)."""
    counts = Counter(clip.source_id for clip in project.clips if clip.source_id)
    for record in getattr(project, "other_sequences", {}).values():
        counts.update(clip.get("source_id") for clip in record.get("clips", []) if clip.get("source_id"))
    return counts


def short_duration(milliseconds: int) -> str:
    """4:12, or 1:02:03 from an hour up."""
    seconds = max(0, int(milliseconds)) // 1000
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02}:{seconds:02}" if hours else f"{minutes}:{seconds:02}"


def fps_text(fps: float) -> str:
    """25, 29.97, 23.976."""
    return f"{float(fps):.3f}".rstrip("0").rstrip(".") if fps and fps > 0 else ""


def used_text(used: int) -> str:
    return "not used yet" if not used else "used once" if used == 1 else f"used {used} times"


def column_text(key: str, source, used: int = 0) -> str:
    """The text of one column for one media item ("" when the field does not apply)."""
    if key == "name":
        return source.name
    if key == "type":
        return source.media_type
    if key == "duration":
        return "" if source.media_type == "Image" else short_duration(source.duration_ms)
    if key == "fps":
        return fps_text(source.fps) if source.media_type == "Video" else ""
    if key == "size":
        return f"{source.width}x{source.height}" if source.width and source.height else ""
    if key == "inout":
        out_ms = source.source_out_ms
        if not source.source_in_ms and not out_ms:
            return ""
        return f"{short_duration(source.source_in_ms)} - {short_duration(out_ms or source.duration_ms)}"
    if key == "label":
        return source.label.capitalize()
    if key == "bin":
        return source.bin
    if key == "used":
        return str(used)
    raise KeyError(key)


def sort_value(key: str, source, used: int = 0):
    """What a column sorts by: numbers as numbers, empty values after the others."""
    if key == "name":
        return source.name.casefold()
    if key == "type":
        return source.media_type
    if key == "duration":
        return -1 if source.media_type == "Image" else source.duration_ms
    if key == "fps":
        return source.fps if source.media_type == "Video" else -1
    if key == "size":
        return source.width * source.height
    if key == "inout":
        return (source.source_in_ms, source.source_out_ms or source.duration_ms)
    if key == "label":
        from project import MEDIA_LABELS
        order = list(MEDIA_LABELS)
        return (source.label == "", order.index(source.label) if source.label in order else len(order))
    if key == "bin":
        return (source.bin == "", source.bin.casefold())
    if key == "used":
        return used
    raise KeyError(key)


def source_summary(source, used: int = 0) -> str:
    """The preview header's one line: "1920x1080 · 25 fps · 4:12 · used 3 times"."""
    size = column_text("size", source)
    if source.media_type == "Audio":
        parts = ["sound only", short_duration(source.duration_ms)]
    elif source.media_type == "Image":
        parts = [size, "still picture"]
    else:
        fps = fps_text(source.fps)
        parts = [size, f"{fps} fps" if fps else "", short_duration(source.duration_ms)]
    return " · ".join(part for part in (*parts, used_text(used)) if part)


def colour_line(source) -> str:
    """The Media Bin tooltip's colour line for a picture (C20, colour_management): its colour space and whether
    the owner chose it or it was found in the file, then the warning when it cannot be honoured; "" for sound."""
    if getattr(source, "media_type", "") not in ("Video", "Image") or not getattr(source, "has_video", True):
        return ""
    import colour_management
    lines = [colour_management.describe(source), colour_management.warning(source)]
    return "\n".join(line for line in lines if line)


def selection_text(selected: int, shown: int, total: int) -> str:
    """ "1 of 60 selected", and how many the search or the bin hides."""
    if not total:
        return "No media yet"
    text = f"{selected} of {shown} selected"
    if shown < total:
        text += f" ({total - shown} hidden by the search or the bin)"
    return text


class LocalFileDrops:
    """Shared by the list and the picture grid: local files dropped from Explorer are imported; a drag out carries
    the selected media's IDs. The class using it has the filesDropped and feedbackRequested signals and
    selected_source_ids()."""

    def create_drag_mime(self) -> QMimeData:
        return source_ids_mime(self.selected_source_ids())

    def startDrag(self, supported_actions) -> None:  # noqa: N802 - Qt's name
        mime = self.create_drag_mime()
        if not parse_source_ids(mime):
            return
        drag = QDrag(self)
        drag.setMimeData(mime)
        self.feedbackRequested.emit("Drag media onto a compatible timeline track; Esc cancels.")
        drag.exec(Qt.DropAction.CopyAction, Qt.DropAction.CopyAction)

    def _accept_local_drop(self, event) -> bool:
        if local_drop_paths(event.mimeData()):
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
            return True
        event.ignore()
        self.feedbackRequested.emit("Drop local files from Windows Explorer here. "
                                    "Timeline media is dragged to a track.")
        return False

    def dragEnterEvent(self, event) -> None:  # noqa: N802
        self._accept_local_drop(event)

    def dragMoveEvent(self, event) -> None:  # noqa: N802
        self._accept_local_drop(event)

    def dropEvent(self, event) -> None:  # noqa: N802
        paths = local_drop_paths(event.mimeData())
        if not paths:
            event.ignore()
            self.feedbackRequested.emit("Only local file drops can be imported into the Media Bin.")
            return
        event.setDropAction(Qt.DropAction.CopyAction)
        event.accept()
        self.filesDropped.emit(paths)


class MediaBinTable(LocalFileDrops, QTableWidget):
    filesDropped = Signal(list)
    feedbackRequested = Signal(str)
    sortChanged = Signal()

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.setAcceptDrops(True)
        self.viewport().setAcceptDrops(True)
        self.setDragEnabled(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)
        self.setDefaultDropAction(Qt.DropAction.CopyAction)
        self.setDropIndicatorShown(False)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setAccessibleDescription(
            "Drop local files here to import. Drag selected media onto a compatible timeline track."
        )
        self.sort_key: str | None = None   # None: import order
        self.sort_descending = False
        self.visible_columns: tuple[str, ...] = COLUMN_KEYS

    EMPTY_HINT = "No media yet.\nClick Import Media… (Ctrl+I)\nor drag video, audio and image files here."

    def setup_columns(self, visible=DEFAULT_COLUMNS) -> None:
        """Every column of COLUMNS, the chosen ones shown; a click on a title sorts, a right-click picks columns."""
        self.setColumnCount(len(COLUMNS))
        self.setHorizontalHeaderLabels([title for _key, title in COLUMNS])
        header = self.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for column in range(1, len(COLUMNS)):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionsClickable(True)
        header.setSortIndicatorShown(False)
        header.sectionClicked.connect(self._title_clicked)
        header.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        header.customContextMenuRequested.connect(lambda point: self.column_menu().exec(header.mapToGlobal(point)))
        header.setToolTip("Click a title to sort (again for the other way, a third time for import order). "
                          "Right-click to choose the columns.")
        self.set_visible_columns(visible)

    def set_visible_columns(self, keys) -> None:
        """Show these columns (Name always shows), hide the others."""
        chosen = {"name", *(key for key in keys if key in COLUMN_KEYS)}
        self.visible_columns = tuple(key for key in COLUMN_KEYS if key in chosen)
        for column, key in enumerate(COLUMN_KEYS[:self.columnCount()]):
            self.setColumnHidden(column, key not in chosen)

    def toggle_column(self, key: str, shown: bool) -> None:
        keys = [k for k in self.visible_columns if k != key] + ([key] if shown else [])
        self.set_visible_columns(keys)

    def column_menu(self, parent=None) -> QMenu:
        """The columns to show (checked) and a way back to import order."""
        menu = QMenu(parent or self)
        menu.setToolTipsVisible(True)
        for key, title in COLUMNS:
            action = menu.addAction(title)
            action.setCheckable(True)
            action.setChecked(key in self.visible_columns)
            action.setEnabled(key != "name")
            action.setData(key)
            if key == "used":
                action.setToolTip("How many clips use the media, in every sequence of the project.")
            action.toggled.connect(lambda on, key=key: self.toggle_column(key, on))
        menu.addSeparator()
        unsort = menu.addAction("Import Order (No Sorting)")
        unsort.setEnabled(self.sort_key is not None)
        unsort.triggered.connect(lambda: self.set_sort(None))
        return menu

    def _title_clicked(self, column: int) -> None:
        if not 0 <= column < len(COLUMN_KEYS):
            return
        key = COLUMN_KEYS[column]
        if key != self.sort_key:
            self.set_sort(key, False)
        elif not self.sort_descending:
            self.set_sort(key, True)
        else:
            self.set_sort(None)

    def set_sort(self, key: str | None, descending: bool = False) -> None:
        """Sort by a column (None: import order) and ask the window to fill the list again (sortChanged)."""
        self.sort_key = key if key in COLUMN_KEYS else None
        self.sort_descending = bool(descending) and self.sort_key is not None
        header = self.horizontalHeader()
        header.setSortIndicatorShown(self.sort_key is not None)
        if self.sort_key is not None:
            header.setSortIndicator(COLUMN_KEYS.index(self.sort_key), Qt.SortOrder.DescendingOrder
                                    if self.sort_descending else Qt.SortOrder.AscendingOrder)
        self.sortChanged.emit()

    def order_sources(self, sources, used=None) -> list:
        """The media in the list's order: import order, or sorted by the chosen column (ties keep import order)."""
        sources = list(sources)
        if self.sort_key is None:
            return sources
        used = used or {}
        return sorted(sources, key=lambda source: sort_value(self.sort_key, source, used.get(source.id, 0)),
                      reverse=self.sort_descending)

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        if self.rowCount() == 0:
            from PySide6.QtGui import QPainter
            painter = QPainter(self.viewport())
            painter.setPen(self.palette().color(self.palette().ColorRole.PlaceholderText))
            painter.drawText(self.viewport().rect().adjusted(12, 12, -12, -12),
                             Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, self.EMPTY_HINT)
            painter.end()

    def selected_source_ids(self) -> list[str]:
        ids = []
        for index in sorted(self.selectionModel().selectedRows(0), key=lambda index: index.row()):
            item = self.item(index.row(), 0)
            source_id = item.data(Qt.ItemDataRole.UserRole) if item else None
            if isinstance(source_id, str) and source_id and source_id not in ids:
                ids.append(source_id)
        return ids
