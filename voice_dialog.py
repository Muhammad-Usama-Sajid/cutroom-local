"""Edit > Generate Voice-over...: the script, its language, a Gemini voice and a reading style, the cost before
anything is sent, and Generate (voice_generate.py; deep research report 07, rank 22).

The dialog only collects the values. While the owner types it checks the script the way the command will (Quran
verses and requests for someone's voice are refused with a plain sentence, and Generate stays off) and shows the
estimate from model_catalog's dated price. The window then makes the voice in a background job and places it with
audio.generate_voice (one undo).
"""

from __future__ import annotations

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFormLayout, QPlainTextEdit, QVBoxLayout)

import ui_kit
import voice_generate as vg

INTRO = ("Gemini reads your script in the voice you choose. The file is marked as a synthetic voice, and the "
         "publishing checks set the platforms' AI label for it. Quran recitation is never made by a machine voice, "
         "and no voice imitates a person.")
LEAVES = "What leaves this PC: only the words of the script, sent to Google (Gemini). Nothing else."


class VoiceOverDialog(QDialog):
    """``model``: the voice model the video's engine uses (its price is shown); ``mode_words``: the video's mode
    in words ("Paid, budget $1.00, $0.12 spent")."""

    def __init__(self, parent=None, *, model: str = vg.DEFAULT_MODEL, mode_words: str = ""):
        super().__init__(parent)
        self.setWindowTitle("Generate Voice-over")
        self.model = model
        self.resize(560, 460)
        layout = QVBoxLayout(self)
        layout.setSpacing(ui_kit.SPACE[1])
        layout.addWidget(ui_kit.hint(INTRO))
        self.script = QPlainTextEdit()
        self.script.setPlaceholderText("Write or paste the narration here (at most 5 000 characters).")
        layout.addWidget(self.script, 1)
        form = QFormLayout()
        self.language = QComboBox()
        for code, name in vg.LANGUAGES.items():
            self.language.addItem(name, code)
        form.addRow("Language", self.language)
        self.voice = QComboBox()
        for name, words in vg.VOICES:
            self.voice.addItem(f"{name} ({words})", name)
        self.voice.setToolTip(vg.VOICES_NOTE)
        form.addRow("Voice", self.voice)
        self.style = QComboBox()
        for key in vg.STYLES:
            self.style.addItem(key.capitalize() if key else "Plain", key)
        form.addRow("Reading", self.style)
        layout.addLayout(form)
        self.estimate = ui_kit.caption()
        layout.addWidget(self.estimate)
        self.problem = ui_kit.hint()
        self.problem.setVisible(False)
        layout.addWidget(self.problem)
        layout.addWidget(ui_kit.caption(LEAVES + (f" This video: {mode_words}." if mode_words else "")))
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.generate_button = self.buttons.addButton("Generate", QDialogButtonBox.ButtonRole.AcceptRole)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(300)
        self._timer.timeout.connect(self.refresh)
        self.script.textChanged.connect(self._timer.start)
        for box in (self.language, self.voice, self.style):
            box.currentIndexChanged.connect(self._timer.start)
        self.refresh()

    def values(self) -> dict:
        return {"script": self.script.toPlainText().strip(), "language": self.language.currentData(),
                "voice": self.voice.currentData(), "style": self.style.currentData()}

    def refresh(self) -> str:
        """Check the script and show the estimate; the refusal sentence ("" when it may be generated)."""
        values = self.values()
        problem = ""
        try:
            vg.check_request(**values)
        except vg.VoiceRefused as error:
            problem = str(error)
        try:
            words = vg.estimate_words(values["script"], self.model) if values["script"] else ""
        except vg.VoiceRefused as error:
            words, problem = "", problem or str(error)
        self.estimate.setText(words or "The cost is shown here once the script is written.")
        empty = not values["script"]
        self.problem.setText("" if empty else problem)
        self.problem.setVisible(bool(problem) and not empty)
        self.generate_button.setEnabled(not problem)
        return problem


__all__ = ["VoiceOverDialog"]
