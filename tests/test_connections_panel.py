"""Settings > Connections... offscreen: rows grouped by job, the "$" mark, the free path, states and their token
colours, Connect / Test / Disconnect with a fake network and no real key store (a temporary data folder)."""

import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QWidget

import ai_providers
import connections
import connections_panel
import ui_theme

FAKE_KEY = "AIzaSyFAKEpanelKey0123456789abcdefg"


def transport(works: bool):
    def answer(method, url, headers, body, timeout):
        if not works:
            return 401, json.dumps({"error": {"code": 401, "message": "API key not valid.",
                                              "status": "UNAUTHENTICATED"}})
        if method == "GET":
            return 200, json.dumps({"models": [{"name": "models/gemini-flash-latest",
                                                "supportedGenerationMethods": ["generateContent"]}]})
        return 200, json.dumps({"candidates": []})
    return answer


class ConnectionsPanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.data = Path(folder.name)
        self.links = connections.Connections(self.data, ai_providers.AISettings(self.data))
        self.asked = []
        self.dialog = connections_panel.ConnectionsDialog(
            self.links, ask_key=lambda title: self.asked.append(title) or None, confirm=lambda text: True,
            background=False)
        self.addCleanup(self.dialog.deleteLater)

    def texts(self, widget) -> str:
        return "\n".join(label.text() for label in widget.findChildren(QLabel))

    def test_rows_grouped_by_job(self):
        self.assertEqual(self.dialog.group_titles,
                         ["Plans and vision", "Transcription", "Voice", "Translation", "Backup"])
        self.assertEqual(sorted(self.dialog.rows), sorted(connections.BY_ID))
        for service_id, row in self.dialog.rows.items():
            item = connections.BY_ID[service_id]
            with self.subTest(service_id):
                words = self.texts(row)
                self.assertIn(f"Free without it: {item.fallback}", words)
                self.assertIn("Price: ", words)
                self.assertIn("What leaves this PC: ", words)
                self.assertIn("Switches on: ", words)
                self.assertFalse(row.paid_mark.isHidden(), "the $ mark")
                self.assertEqual(row.paid_mark.text(), "$")
                buttons = [button.text() for button in row.findChildren(QPushButton)]
                if item.live:
                    self.assertEqual(buttons, ["Connect...", "Test", "Disconnect"])
                    self.assertFalse(row.test_button.isEnabled(), "nothing to test without a key")
                    self.assertEqual(row.status.state, connections.NOT_CONNECTED)
                else:
                    self.assertEqual(buttons, [], "a coming service has no key field and no test")
                    self.assertEqual(row.status.state, connections.COMING)
        self.assertIn("works free", self.texts(self.dialog))
        self.assertIn("Keys are kept in: ", self.texts(self.dialog))

    def test_connect_test_disconnect(self):
        row = self.dialog.rows["gemini"]
        self.dialog.connect_service("gemini")  # The box answered Cancel: nothing changes.
        self.assertEqual(self.asked, ["Gemini (Google)"])
        self.assertEqual(row.status.state, connections.NOT_CONNECTED)
        self.assertTrue(self.dialog.connect_service("gemini", FAKE_KEY))
        self.assertEqual(row.status.state, connections.CONNECTED)
        self.assertEqual(row.state.text(), "Connected")
        self.assertIn(ui_theme.color("state.ok").name(), row.state.styleSheet())
        self.assertEqual(row.connect_button.text(), "Change Key...")
        self.assertTrue(row.test_button.isEnabled())
        self.assertFalse(row.where.isHidden())
        self.assertIn("Your key is kept in: ", row.where.text())
        self.assertNotIn(FAKE_KEY, self.texts(self.dialog))
        self.links.transport = transport(False)
        self.dialog.test_service("gemini")
        self.assertEqual(row.state.text(), "Key failed")
        self.assertIn(ui_theme.color("state.danger").name(), row.state.styleSheet())
        self.assertIn("did not accept", row.words.text())
        self.links.transport = transport(True)
        self.dialog.test_service("gemini")
        self.assertEqual(row.state.text(), "Connected")
        self.assertIn("works", row.words.text())
        self.assertTrue(self.dialog.disconnect_service("gemini"))
        self.assertEqual(row.state.text(), "Not connected")
        self.assertEqual(self.links.settings.key("gemini"), "")

    def test_a_refused_key_says_why(self):
        self.assertFalse(self.dialog.connect_service("gemini", "two words"))
        row = self.dialog.rows["gemini"]
        self.assertIn("space", row.words.text())
        self.assertEqual(row.status.state, connections.NOT_CONNECTED)

    def test_spending_shown(self):
        self.links.ledger.record("v", {"usd": 0.42, "provider": "gemini"})
        dialog = connections_panel.ConnectionsDialog(self.links, background=False)
        self.addCleanup(dialog.deleteLater)
        dialog.connect_service("gemini", FAKE_KEY)
        self.assertIn("$0.42", dialog.total.text())
        self.assertEqual(dialog.rows["gemini"].spent.text(), "Spent this month: $0.42.")

    def test_show_dialog_from_a_window(self):
        window = QWidget()  # A window without Auto Edit or a project: its own settings, no video.
        window.data_dir = self.data
        self.addCleanup(window.deleteLater)
        opened = []
        # mock removes the stand-in afterwards. Setting the inherited QDialog.exec back by hand left a copy of the
        # real exec on ConnectionsDialog itself, which hid the Self-Test's patch on QDialog.exec: in the full suite
        # Settings > Connections... then opened a real modal dialog and the Self-Test froze (exit code 3).
        with mock.patch.object(connections_panel.ConnectionsDialog, "exec",
                               lambda dialog: opened.append(dialog) or 0):
            dialog = connections_panel.show_dialog(window)
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(opened, [dialog])
        self.assertIsNone(dialog.project_id)
        self.assertNotIn("exec", vars(connections_panel.ConnectionsDialog), "no exec left behind on the class")


if __name__ == "__main__":
    unittest.main()
