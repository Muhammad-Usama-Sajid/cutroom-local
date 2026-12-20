"""Auto Edit > Set Up Local AI: the PC check, the recommended model and one-click install (ai_local.py).

The dialog shows what the PC has (processor and cores, memory, free disk, graphics with their own memory -
system_profile), recommends the largest Qwen3 model that runs comfortably and says why, with its download size,
the memory it uses and its limits (owner's decisions S04 and 24). The Advanced button shows the manual choice: any
model, and the processor or graphics-card build. A model that does not suit this PC - too little memory, a vision
model without a graphics card, a graphics-card build larger than the card's own memory - is marked in the list and
warned about in plain words, and so is an installed one (the owner's 8 GB laptop with Qwen3-VL 4B, 13 November).
Nothing is downloaded until the owner presses Download and Install (a model that does not suit the PC is asked
about once more); the download shows a progress bar (stoppable; it continues where it stopped). When it is done,
Auto Edit plans with this local model (nothing leaves the PC).
"""

from __future__ import annotations

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFormLayout, QLabel, QMessageBox, QProgressBar,
                               QPushButton, QVBoxLayout, QWidget)

import ai_local
import ui_kit
import ui_theme

MARKS = {"fits": "", "slow": " (too large for this PC: slow)", "no": " (will not fit on this PC)"}


class _Signals(QObject):
    progress = Signal(str, float, float)


def _warning_label() -> QLabel:
    label = QLabel()
    label.setWordWrap(True)
    label.setStyleSheet(f"color: {ui_theme.color('state.warning').name()};")
    label.hide()
    return label


class LocalSetupDialog(QDialog):
    """installRequested(model key, build) - the window downloads on a worker and reports progress here."""
    installRequested = Signal(str, str)
    stopRequested = Signal()

    def __init__(self, check: dict, current: dict | None = None, parent=None):
        super().__init__(parent)
        self.check = dict(check)
        self.setWindowTitle("Auto Edit - Set Up Local AI")
        self.setMinimumWidth(580)
        layout = QVBoxLayout(self)
        intro = QLabel("A local model plans Auto Edit on this PC: nothing leaves it, and it works offline. Cutroom "
                       "downloads llama.cpp and a Qwen3 model (Apache-2.0) once and checks both against their "
                       "published checksums.")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        pc = ui_kit.caption(f"This PC: {check.get('summary') or 'not known'}.")
        layout.addWidget(pc)
        recommended = check.get("recommended") if check.get("recommended") in ai_local.MODELS else "qwen3-4b"
        self.recommended = recommended
        self.advice_label = QLabel(self._recommendation_text(recommended))
        self.advice_label.setWordWrap(True)
        layout.addWidget(self.advice_label)
        self.advanced_button = QPushButton("Advanced...")
        self.advanced_button.setCheckable(True)
        self.advanced_button.setToolTip("Choose the model and the build yourself.")
        self.advanced_button.toggled.connect(self._advanced)
        layout.addWidget(self.advanced_button)
        self.manual = QWidget()
        form = QFormLayout(self.manual)
        form.setContentsMargins(0, 0, 0, 0)
        self.model = QComboBox()
        for key, model in ai_local.MODELS.items():
            level = self._advice(key, "cpu")["level"]
            label = f"{model['title']} - {ai_local.model_need(key)['download_gb']:.1f} GB" + MARKS.get(level, "")
            if key == recommended:
                label += " (recommended for this PC)"
            self.model.addItem(label, key)
        self.model.setCurrentIndex(max(0, self.model.findData(recommended)))
        self.model.setAccessibleName("Local model")
        form.addRow("Model", self.model)
        self.build = QComboBox()
        for key, build in ai_local.BUILDS.items():
            self.build.addItem(build["title"], key)
        self.build.setCurrentIndex(max(0, self.build.findData(check.get("build", "cpu"))))
        self.build.setAccessibleName("llama.cpp build")
        form.addRow("Runs on", self.build)
        self.manual.hide()
        layout.addWidget(self.manual)
        self.details = ui_kit.caption()
        layout.addWidget(self.details)
        self.warning = _warning_label()
        layout.addWidget(self.warning)
        note = ui_kit.caption("Planning with a local model takes a few minutes on a laptop (it reads the whole "
                              "transcript). Closing other programs while it plans helps.")
        layout.addWidget(note)
        installed = ai_local.MODELS.get((current or {}).get("model_key"), {}).get("title", "?") if current else ""
        self.status = QLabel(f"Installed: {installed or 'nothing yet'}.")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.installed_warning = _warning_label()
        if current and current.get("model_key") in ai_local.MODELS:
            warning = self._advice(current["model_key"], current.get("build", "cpu"))["warning"]
            if warning:
                self.installed_warning.setText(f"The installed model: {warning}")
                self.installed_warning.show()
        layout.addWidget(self.installed_warning)
        # The installed model runs on the processor while this PC's graphics card could run it (ai_local.card_switch):
        # one click downloads the graphics-card version of llama.cpp and keeps the model.
        self.current = dict(current or {})
        self.card_note = QLabel(f"The installed model runs on the processor. This PC's graphics card "
                                f"({card_name(check)}) runs it much faster: Use the Graphics Card downloads the "
                                f"graphics-card version of llama.cpp ({ai_local.BUILDS['vulkan']['size'] / 1e6:.0f} "
                                "MB, checked) and keeps the model.")
        self.card_note.setWordWrap(True)
        self.card_button = QPushButton("Use the Graphics Card")
        self.card_button.setToolTip("Run Cutroom's installed model on the graphics card.")
        self.card_button.clicked.connect(self.use_card)
        offer = ai_local.card_switch(current, check)
        self.card_note.setVisible(offer)
        self.card_button.setVisible(offer)
        layout.addWidget(self.card_note)
        layout.addWidget(self.card_button)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.hide()
        layout.addWidget(self.bar)
        buttons = QDialogButtonBox()
        self.install_button = buttons.addButton("Download and Install", QDialogButtonBox.ButtonRole.ActionRole)
        self.stop_button = QPushButton("Stop")
        self.stop_button.hide()
        buttons.addButton(self.stop_button, QDialogButtonBox.ButtonRole.ActionRole)
        self.close_button = buttons.addButton(QDialogButtonBox.StandardButton.Close)
        self.install_button.clicked.connect(self._install)
        self.stop_button.clicked.connect(self.stopRequested.emit)
        self.close_button.clicked.connect(self.reject)
        layout.addWidget(buttons)
        self.signals = _Signals(self)
        self.signals.progress.connect(self._progress)
        self.model.currentIndexChanged.connect(self._chosen)
        self.build.currentIndexChanged.connect(self._chosen)
        self._chosen()

    # ----------------------------------------------------------------------------- the advice
    def _advice(self, key: str, build: str) -> dict:
        """ai_local.fit for this PC (the check's own advice for the processor build when the window gave it)."""
        if build == "cpu" and isinstance(self.check.get("advice"), dict) and key in self.check["advice"]:
            return self.check["advice"][key]
        return ai_local.fit(key, self.check, build)

    def _recommendation_text(self, key: str) -> str:
        memory = float(self.check.get("memory_gb") or 0)
        why = f" for {memory:.0f} GB of memory" if memory else ""
        text = f"Recommended for this PC{why}: {ai_local.MODELS[key]['title']}."
        vision = self.check.get("vision_recommended")
        if vision in ai_local.MODELS:
            text += (f" With a graphics card and this much memory, {ai_local.MODELS[vision]['title']} can also look "
                     "at frames (Advanced).")
        elif "graphics_card" in self.check or memory:
            text += (" A vision model that looks at frames needs 12 GB of memory and a graphics card; without one, "
                     "Cutroom's face and scene detectors do that work on this PC.")
        return text

    def _advanced(self, shown: bool) -> None:
        """The manual choice (model and build) shows; hiding it goes back to the recommendation."""
        self.manual.setVisible(shown)
        if not shown:
            self.model.setCurrentIndex(max(0, self.model.findData(self.recommended)))
            self.build.setCurrentIndex(max(0, self.build.findData(self.check.get("build", "cpu"))))
        self._chosen()

    def choice(self) -> tuple[str, str]:
        """(model key, build) that Download and Install would install."""
        return self.model.currentData(), self.build.currentData()

    def _chosen(self, _index=None) -> None:
        key, build = self.choice()
        self.details.setText(ai_local.limits_text(key))
        warning = self._advice(key, build)["warning"]
        self.warning.setText(f"Warning: {warning}" if warning else "")
        self.warning.setVisible(bool(warning))

    # ----------------------------------------------------------------------------- install
    def _install(self) -> None:
        key, build = self.choice()
        advice = self._advice(key, build)
        if advice["level"] != "fits":
            answer = QMessageBox.question(
                self, "Set Up Local AI", f"{advice['warning']}\n\nDownload and install "
                f"{ai_local.MODELS[key]['title']} anyway?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
            if answer != QMessageBox.StandardButton.Yes:
                return
        self.install_button.setEnabled(False)
        self.model.setEnabled(False)
        self.build.setEnabled(False)
        self.advanced_button.setEnabled(False)
        self.stop_button.show()
        self.bar.show()
        self.status.setText("Starting the download...")
        self.installRequested.emit(key, build)

    def use_card(self) -> None:
        """The installed model on the graphics-card build (installRequested with the same model, "vulkan")."""
        key = self.current.get("model_key")
        if key not in ai_local.MODELS or not self.card_button.isEnabled():
            return
        for widget in (self.install_button, self.model, self.build, self.advanced_button, self.card_button):
            widget.setEnabled(False)
        self.stop_button.show()
        self.bar.show()
        self.status.setText("Starting the download of the graphics-card version...")
        self.installRequested.emit(key, "vulkan")

    def report(self, text: str, done: float, total: float) -> None:
        """Thread-safe progress (called from the download worker)."""
        self.signals.progress.emit(text, float(done), float(total))

    def _progress(self, text: str, done: float, total: float) -> None:
        self.bar.setValue(int(1000 * done / total) if total else 0)
        self.status.setText(f"Downloading {text}: {done / 1024 ** 2:.0f} of {total / 1024 ** 2:.0f} MB")

    def finished_install(self, message: str, ok: bool) -> None:
        self.stop_button.hide()
        self.install_button.setEnabled(not ok)
        self.model.setEnabled(not ok)
        self.build.setEnabled(not ok)
        self.advanced_button.setEnabled(not ok)
        self.card_button.setEnabled(not ok)
        self.status.setText(message)
        if ok:
            self.bar.setValue(1000)
            self.installed_warning.hide()
            self.card_note.hide()
            self.card_button.hide()


def card_name(check: dict) -> str:
    """The dedicated graphics card of a PC check in words ("NVIDIA GeForce RTX 2060, 6.0 GB of its own")."""
    cards = [item for item in check.get("graphics") or () if isinstance(item, dict) and item.get("own_memory")]
    if cards:
        card = max(cards, key=lambda item: float(item.get("vram_gb") or 0))
        return f"{card.get('name', 'graphics card')}, {float(card.get('vram_gb') or 0):.1f} GB of its own"
    names = [name for name in check.get("adapters") or () if ai_local.has_graphics_card([name])]
    return names[0] if names else "the graphics card"


CARD_OFFER = ("Cutroom's own model plans on the processor on this PC, but the graphics card ({card}) can run it many "
              "times faster. Download the graphics-card version of llama.cpp ({size} MB, checked) and use it? The "
              "model stays as it is.")
CARD_USE, CARD_KEEP = "Use the Graphics Card", "Keep the Processor"


def ask_use_card(parent, card: str) -> str | None:
    """The one-time offer (AutoEditController.offer_card): "card", "keep", or None when the window was closed
    (asked again next session)."""
    box = QMessageBox(QMessageBox.Icon.Question, "Auto Edit - Faster AI",
                      CARD_OFFER.format(card=card, size=round(ai_local.BUILDS["vulkan"]["size"] / 1e6)),
                      QMessageBox.StandardButton.NoButton, parent)
    use = box.addButton(CARD_USE, QMessageBox.ButtonRole.AcceptRole)
    keep = box.addButton(CARD_KEEP, QMessageBox.ButtonRole.ActionRole)
    later = box.addButton("Later", QMessageBox.ButtonRole.RejectRole)  # Escape / the window's X: not answered.
    later.hide()
    box.setEscapeButton(later)
    box.setDefaultButton(use)
    box.exec()
    clicked = box.clickedButton()
    box.deleteLater()
    return "card" if clicked is use else "keep" if clicked is keep else None


__all__ = ["CARD_KEEP", "CARD_OFFER", "CARD_USE", "LocalSetupDialog", "MARKS", "ask_use_card", "card_name"]
