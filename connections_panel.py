"""Settings > Connections...: the paid add-ons in one list (connections.py; deep research report 07, rank 1).

Everything in Cutroom works free; a service here is connected only if the owner wants what it adds. The list is
grouped by job (Plans and vision, Transcription, Voice, Translation, Backup). Each row: the name with a "$" mark
for a paid service and its state (Not connected, Connected, Key failed, Over budget, Coming), what it is for,
"Free without it: ...", the dated price, what leaves this PC, what it switches on, the month's spending, and for a
service Cutroom already uses Connect (paste a key) / Test (one tiny request) / Disconnect. A service Cutroom does
not use yet is "Coming", with no key field and no test. The page says where the keys are kept (Windows Credential
Manager, or the encrypted file when Credential Manager does not work here).

Widgets from ui_kit, colours only from ui_theme tokens (docs/UI_SYSTEM.md).
"""

from __future__ import annotations

import threading

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QFrame, QHBoxLayout, QInputDialog, QLabel, QLineEdit,
                               QMessageBox, QPushButton, QScrollArea, QVBoxLayout, QWidget)

import ai_budget
import connections
import ui_kit
import ui_theme

STATE_TOKENS = {connections.CONNECTED: "state.ok", connections.KEY_FAILED: "state.danger",
                connections.OVER_BUDGET: "state.warning", connections.NOT_CONNECTED: "text.muted",
                connections.COMING: "text.faint"}
PAID_TIP = ("A paid service: each request costs money. Cutroom shows the price before a request and keeps to the "
            "video's budget.")
INTRO = ("Everything in Cutroom works free without these. Connect a service only if you want what it adds: with no "
         "key, Cutroom uses the free path shown on each row. A paid request always shows its price first and stays "
         "inside the video's budget (Local / Paid / Mixed, chosen for each video).")


class ServiceRow(QFrame):
    """One service: its words, its state, and its buttons (live services only)."""

    def __init__(self, dialog: "ConnectionsDialog", item: connections.Service):
        super().__init__()
        self.dialog, self.item = dialog, item
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self.setObjectName(f"connection_{item.id}")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(ui_kit.SPACE[1], ui_kit.SPACE[1], ui_kit.SPACE[1], ui_kit.SPACE[1])
        layout.setSpacing(ui_kit.SPACE[0])
        head = QHBoxLayout()
        head.setSpacing(ui_kit.SPACE[1])
        self.name = ui_kit.section_title(item.title)
        head.addWidget(self.name)
        self.paid_mark = QLabel("$")
        self.paid_mark.setToolTip(PAID_TIP)
        self.paid_mark.setAccessibleName("Paid service")
        self.paid_mark.setStyleSheet(f"color: {ui_theme.color('state.warning').name()}; font-weight: 600;")
        self.paid_mark.setVisible(item.paid)
        head.addWidget(self.paid_mark)
        head.addStretch(1)
        self.state = QLabel()
        head.addWidget(self.state)
        layout.addLayout(head)
        layout.addWidget(ui_kit.hint(item.purpose))
        self.free = ui_kit.hint(f"Free without it: {item.fallback}")
        layout.addWidget(self.free)
        self.price = ui_kit.caption(f"Price: {connections.price_line(item)}")
        self.price.setToolTip(connections.price_source(item))
        layout.addWidget(self.price)
        self.leaves = ui_kit.caption(f"What leaves this PC: {item.leaves}")
        layout.addWidget(self.leaves)
        switched = "; ".join(f"{feature.name} (free: {feature.free})" for feature in item.features)
        self.features = ui_kit.caption(f"Switches on: {switched}.")
        layout.addWidget(self.features)
        self.note = ui_kit.caption(item.note)
        self.note.setVisible(bool(item.note))
        layout.addWidget(self.note)
        self.spent = ui_kit.caption()
        layout.addWidget(self.spent)
        self.where = ui_kit.caption()
        layout.addWidget(self.where)
        self.words = ui_kit.caption()
        layout.addWidget(self.words)
        self.connect_button = self.test_button = self.disconnect_button = None
        if item.live:
            buttons = QHBoxLayout()
            buttons.setSpacing(ui_kit.SPACE[1])
            self.connect_button = QPushButton("Connect...")
            self.connect_button.setToolTip(f"Paste your {item.title} API key. It is kept on this PC only.")
            self.connect_button.clicked.connect(lambda: dialog.connect_service(item.id))
            self.test_button = QPushButton("Test")
            self.test_button.setToolTip("One tiny request with your key (less than a tenth of a US cent), to see "
                                        "that it works. Nothing else is sent.")
            self.test_button.clicked.connect(lambda: dialog.test_service(item.id))
            self.disconnect_button = QPushButton("Disconnect")
            self.disconnect_button.setToolTip("Delete the key from this PC; Cutroom uses the free path again.")
            self.disconnect_button.clicked.connect(lambda: dialog.disconnect_service(item.id))
            for button in (self.connect_button, self.test_button, self.disconnect_button):
                buttons.addWidget(button)
            if item.key_page:
                link = QLabel(f'<a href="{item.key_page}">Get a key</a>')
                link.setOpenExternalLinks(True)
                link.setToolTip(item.key_page)
                buttons.addWidget(link)
            buttons.addStretch(1)
            layout.addLayout(buttons)
        self.refresh()

    def refresh(self) -> None:
        status = self.dialog.connections.status(self.item.id, self.dialog.project_id)
        self.status = status
        self.state.setText(status.title)
        self.state.setStyleSheet(f"color: {ui_theme.color(STATE_TOKENS[status.state]).name()}; font-weight: 600;")
        self.state.setToolTip(status.words)
        self.state.setAccessibleName(f"{self.item.title}: {status.title}")
        message = self.dialog.messages.get(self.item.id, "")
        self.words.setText(message or status.words)
        if not self.item.live:
            self.spent.setVisible(False)
            self.where.setVisible(False)
            return
        connected = status.state != connections.NOT_CONNECTED
        self.spent.setText(self.dialog.connections.spent_words(self.item.id))
        self.where.setText(f"Your key is kept in: {self.dialog.connections.where(self.item.id)}" if connected
                           else "")
        self.where.setVisible(connected)
        busy = self.item.id in self.dialog.testing
        self.connect_button.setText("Change Key..." if connected else "Connect...")
        self.connect_button.setEnabled(not busy)
        self.test_button.setEnabled(connected and not busy)
        self.test_button.setText("Testing..." if busy else "Test")
        self.disconnect_button.setEnabled(connected and not busy)


class ConnectionsDialog(QDialog):
    """The Connections page. ``ask_key(title) -> str | None`` and ``confirm(text) -> bool`` replace the input and
    question boxes in tests; ``background=False`` runs Test at once (tests)."""

    test_done = Signal(str, object)

    def __init__(self, connections_: connections.Connections, *, project_id: str | None = None, ask_key=None,
                 confirm=None, background: bool = True, parent=None):
        super().__init__(parent)
        self.connections = connections_
        self.project_id = project_id
        self.ask_key = ask_key or self._ask_key
        self.confirm = confirm or self._confirm
        self.background = background
        self.messages: dict[str, str] = {}
        self.testing: set[str] = set()
        self.test_done.connect(self._tested)
        self.setWindowTitle("Connections")
        self.resize(780, 660)
        layout = QVBoxLayout(self)
        layout.setSpacing(ui_kit.SPACE[1])
        layout.addWidget(ui_kit.hint(INTRO))
        secrets = getattr(self.connections.settings, "secrets", None)
        moved = secrets.migrate() if secrets is not None else []
        self.keys_place = ui_kit.caption(f"Keys are kept in: {self.connections.where()}")
        layout.addWidget(self.keys_place)
        self.moved = ui_kit.caption(
            "Your keys were moved once to Windows Credential Manager: "
            f"{', '.join(connections.BY_ID[name].title if name in connections.BY_ID else name for name in moved)}."
            if moved else "")
        self.moved.setVisible(bool(moved))
        layout.addWidget(self.moved)
        self.total = ui_kit.caption()
        layout.addWidget(self.total)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        body = QWidget()
        rows = QVBoxLayout(body)
        rows.setContentsMargins(0, 0, ui_kit.SPACE[1], 0)
        rows.setSpacing(ui_kit.SPACE[1])
        self.rows: dict[str, ServiceRow] = {}
        self.group_titles: list[str] = []
        for title, items in connections.by_group():
            rows.addWidget(ui_kit.section_title(title))
            self.group_titles.append(title)
            for item in items:
                row = ServiceRow(self, item)
                self.rows[item.id] = row
                rows.addWidget(row)
        rows.addStretch(1)
        scroll.setWidget(body)
        layout.addWidget(scroll, 1)
        if self.connections.asset_hub_own_gemini_key():
            layout.addWidget(ui_kit.caption("The Asset Hub keeps a Gemini key of its own for pictures (Extensions > "
                                            "Asset Hub > Keys...)."))
        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close.rejected.connect(self.reject)
        layout.addWidget(close)
        self._refresh_total()

    # -- the boxes (tests replace them)
    def _ask_key(self, title: str):
        text, accepted = QInputDialog.getText(self, f"Connect {title}", f"Paste your {title} API key. It is kept "
                                              "on this PC only and never shown again.", QLineEdit.EchoMode.Password)
        return text if accepted else None

    def _confirm(self, text: str) -> bool:
        answer = QMessageBox.question(self, "Connections", text,
                                      QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                                      QMessageBox.StandardButton.Cancel)
        return answer == QMessageBox.StandardButton.Yes

    def _refresh_total(self) -> None:
        spent = sum(self.connections.month_spent().values())
        self.total.setText(f"Spent on paid AI this month, every video together: {ai_budget.usd(spent)}.")

    def _refresh(self, service_id: str) -> None:
        self.rows[service_id].refresh()
        self._refresh_total()

    # -- actions
    def connect_service(self, service_id: str, key: str | None = None) -> bool:
        item = connections.service(service_id)
        if key is None:
            key = self.ask_key(item.title)
            if key is None:
                return False
        try:
            self.messages[service_id] = self.connections.connect(service_id, key)
            ok = True
        except connections.ConnectionsError as error:
            self.messages[service_id] = str(error)
            ok = False
        self._refresh(service_id)
        return ok

    def disconnect_service(self, service_id: str) -> bool:
        item = connections.service(service_id)
        if not self.confirm(f"Disconnect {item.title}? Its key is deleted from this PC; to use it again you paste "
                            "it again. Cutroom uses the free path meanwhile."):
            return False
        try:
            self.messages[service_id] = self.connections.disconnect(service_id)
        except connections.ConnectionsError as error:
            self.messages[service_id] = str(error)
        self._refresh(service_id)
        return True

    def test_service(self, service_id: str) -> None:
        if service_id in self.testing:
            return
        self.testing.add(service_id)
        self.messages[service_id] = "Testing: one tiny request..."
        self._refresh(service_id)
        if not self.background:
            self._tested(service_id, self.connections.test(service_id))
            return

        def run():
            result = self.connections.test(service_id)  # Never raises (ai_providers.check_key).
            try:
                self.test_done.emit(service_id, result)
            except RuntimeError:  # The page was closed meanwhile.
                pass
        threading.Thread(target=run, name=f"connections-test-{service_id}", daemon=True).start()

    def _tested(self, service_id: str, result) -> None:
        self.testing.discard(service_id)
        self.messages[service_id] = result.message
        if service_id in self.rows:
            self._refresh(service_id)


def show_dialog(window) -> ConnectionsDialog:
    """Settings > Connections... from the main window: the window's model settings (the same keys as Auto Edit >
    Model Settings) and the open video, for its budget."""
    import ai_providers
    settings = getattr(getattr(window, "auto_edit", None), "settings", None)
    if settings is None:
        settings = ai_providers.AISettings(window.data_dir)
    project = getattr(getattr(window, "editor", None), "project", None)
    dialog = ConnectionsDialog(connections.Connections(window.data_dir, settings),
                               project_id=getattr(project, "id", None), parent=window)
    dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, False)
    dialog.exec()
    return dialog


__all__ = ["ConnectionsDialog", "INTRO", "PAID_TIP", "STATE_TOKENS", "ServiceRow", "show_dialog"]
