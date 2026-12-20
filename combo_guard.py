"""Dropdowns stay open after the click that opens them.

Qt closes a combo box's list when the mouse button of the click that OPENED it is
released outside the list after a short guard time (the system double-click
interval, often 200-500 ms on Windows) or after the mouse drifted 9 px: Qt treats
it as a cancelled press-drag-release selection. A slow click, a touchpad click or
a short double-click setting therefore opened the list and closed it at once - the
owner's "dropdowns close by themselves" (reported 2026-11-04 and again 2026-11-06).

ComboGuard is one application-wide event filter: it remembers the combo a left
press opened and swallows that click's release when it arrives at the popup
OUTSIDE the list. A release on an item (press, drag into the list, release) still
selects it; a later click outside still closes the list as usual.
"""

from PySide6.QtCore import QEvent, QObject
from PySide6.QtWidgets import QApplication, QComboBox


class ComboGuard(QObject):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._opening = None  # The combo whose opening click is still held.

    def eventFilter(self, watched, event):  # noqa: N802 - Qt API
        kind = event.type()
        if kind == QEvent.Type.MouseButtonPress:
            # A press on an editable combo's text goes to its QLineEdit child, so only the arrow
            # (which opens the list) reaches the combo itself here.
            self._opening = watched if isinstance(watched, QComboBox) else None
            return False
        if kind != QEvent.Type.MouseButtonRelease or self._opening is None:
            return False
        try:
            # The popup is the combo's own child window that holds its list: known by identity, not by the name
            # of Qt's private container class.
            combo = watched.parent()
            if not isinstance(combo, QComboBox) or watched is not combo.view().window():
                return False
            if self._opening is not combo:
                # A press that opened nothing (an empty combo) left the flag behind; this list was opened another
                # way (the keyboard), so its release is Qt's to handle, and the stale flag is forgotten.
                self._opening = None
                return False
            self._opening = None
            viewport = combo.view().viewport()
            point = viewport.mapFromGlobal(event.globalPosition().toPoint())
        except RuntimeError:  # The combo went away meanwhile.
            self._opening = None
            return False
        if viewport.rect().contains(point):
            return False  # Released on the list: a press-drag-release selection.
        return True       # The opening click's own release: keep the list open.


def install(app: QApplication | None = None) -> ComboGuard:
    """Install the guard once per application (idempotent)."""
    app = app or QApplication.instance()
    guard = getattr(app, "_cutroom_combo_guard", None)
    if guard is None:
        guard = ComboGuard(app)
        app.installEventFilter(guard)
        app._cutroom_combo_guard = guard
    return guard


__all__ = ["ComboGuard", "install"]
