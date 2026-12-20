"""Picture and Motion > Generate B-roll Picture... (generate.py; deep research of 13 November 2026, rank 25).

The owner describes a picture (or a short video draft, when Cutroom's model table has a working video model); the
dialog shows, as he types, what the gate understood or why it refuses, and the price before anything is sent
(Generator.plan: the gate, the model, the video's Paid / Mixed mode, the Gemini key, the estimate and what is left
of the video's budget). Generate runs on a worker (window._start_job); the result goes into the asset library with
the licence "Generated" and is placed at the playhead through the command media.generate in ONE undo. When the
selected clip is a generated draft, "Make It Final" renders it again at full quality and switches its clips.
"""

from __future__ import annotations

from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QLabel, QPlainTextEdit,
                               QPushButton, QSpinBox, QVBoxLayout)

import ai_budget
import generate
from ui_kit import hint

LEAVES = ("What leaves this PC: only the words of your description (for Make It Final, also the draft Gemini "
          "made). Google marks every result with SynthID; Publishing sets the AI-made label when it is on the "
          "timeline.")


def generator_for(window) -> generate.Generator:
    """The window's Generator (made once, on the window's data folder), also given to the editor for the command."""
    generator = getattr(window, "_generator", None)
    if generator is None:
        generator = generate.Generator(window.data_dir)
        window._generator = generator
    window.editor.generator = generator
    return generator


def selected_draft(window, generator) -> str:
    """The library id of the selected clip's generated draft, "" when the selection is not one."""
    clip_id = getattr(window.timeline, "selected_clip_id", "")
    if not clip_id:
        return ""
    try:
        clip = window.editor.project.clip(clip_id)
        source = window.editor.project.source(clip.source_id)
    except (KeyError, ValueError, AttributeError):
        return ""
    from pathlib import Path
    for record in generator.library.assets():
        info = record.get("generation") or {}
        if info.get("quality") == "draft" and Path(generator.library.path(record)) == Path(source.path):
            return record["id"]
    return ""


class GenerateDialog(QDialog):
    def __init__(self, window, generator: generate.Generator, draft_id: str = ""):
        super().__init__(window)
        self.window_ = window
        self.generator = generator
        self.draft_id = draft_id
        self.choice: dict | None = None
        self.setWindowTitle("Generate B-roll Picture")
        layout = QVBoxLayout(self)
        intro = QLabel("Describe a calm shot: a sky, the sea, a desert, rain, light through a window, a pattern, a "
                       "texture or a map. People, animals, holy places, text and music are never made. The cheap "
                       "draft comes first; Make It Final renders the draft you like at full quality.")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        form = QFormLayout()
        self.prompt = QPlainTextEdit()
        self.prompt.setPlaceholderText("a calm desert at dawn, soft golden light")
        self.prompt.setMaximumHeight(90)
        form.addRow("Description", self.prompt)
        self.kind = QComboBox()
        self.kind.addItem("Picture", "image")
        if generate.video_available(generator.today()):
            self.kind.addItem("Short video draft", "video")
        form.addRow("Make", self.kind)
        self.aspect = QComboBox()
        for aspect in generate.ASPECTS:
            self.aspect.addItem(aspect, aspect)
        project = window.editor.project
        if project.height > project.width:
            self.aspect.setCurrentIndex(self.aspect.findData("9:16"))
        form.addRow("Shape", self.aspect)
        self.seconds = QSpinBox()
        self.seconds.setRange(*generate.SECONDS)
        self.seconds.setValue(generate.DEFAULT_SECONDS)
        self.seconds.setSuffix(" s")
        form.addRow("Length", self.seconds)
        self.quality = QComboBox()
        for quality in generate.QUALITIES:
            self.quality.addItem(generate.QUALITY_WORDS[quality], quality)
        form.addRow("Quality", self.quality)
        self.place = QCheckBox("Place it at the playhead (one undo)")
        self.place.setChecked(True)
        form.addRow("", self.place)
        layout.addLayout(form)
        self.check = QLabel()
        self.check.setWordWrap(True)
        layout.addWidget(self.check)
        layout.addWidget(hint(LEAVES))
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.go = QPushButton("Generate")
        buttons.addButton(self.go, QDialogButtonBox.ButtonRole.AcceptRole)
        self.final = None
        if draft_id:
            self.final = QPushButton("Make It Final")
            self.final.setToolTip("Render the selected draft again at full quality and switch its clips (one undo).")
            buttons.addButton(self.final, QDialogButtonBox.ButtonRole.ActionRole)
            self.final.clicked.connect(self._make_final)
        self.go.clicked.connect(self._generate)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        for signal in (self.prompt.textChanged, self.kind.currentIndexChanged, self.aspect.currentIndexChanged,
                       self.seconds.valueChanged, self.quality.currentIndexChanged):
            signal.connect(self.refresh)
        self.refresh()

    def values(self) -> dict:
        return {"prompt": self.prompt.toPlainText().strip(), "kind": self.kind.currentData(),
                "quality": self.quality.currentData(), "aspect": self.aspect.currentData(),
                "seconds": self.seconds.value()}

    def _plan_words(self, **values) -> tuple[bool, str]:
        project_id = self.window_.editor.project.id
        try:
            plan = self.generator.plan(project_id, **values)
        except generate.GenerateError as error:
            return False, str(error)
        record = self.generator.ledger.read(project_id)
        left = max(0.0, record["budget_usd"] - record["spent_usd"])
        words = (f"{plan.gate.words()} Price: {plan.words()}. Left in this video's budget: {ai_budget.usd(left)}.")
        notes = [note for note in plan.notes if note not in plan.gate.notes]
        return True, " ".join([words, *notes])

    def refresh(self) -> None:
        values = self.values()
        self.seconds.setEnabled(values["kind"] == "video")
        if not values["prompt"]:
            self.check.setText("Write a description to see what Cutroom understood and the price.")
            self.go.setEnabled(False)
        else:
            works, words = self._plan_words(**values)
            self.check.setText(words)
            self.go.setEnabled(works)
        if self.final is not None:
            works, words = self._plan_words(draft_id=self.draft_id)
            self.final.setEnabled(works)
            self.final.setToolTip(words)

    def _generate(self) -> None:
        self.choice = {**self.values(), "place": self.place.isChecked()}
        self.accept()

    def _make_final(self) -> None:
        self.choice = {"draft_id": self.draft_id, "place": True}
        self.accept()


def open_for_window(window) -> None:
    """Show the dialog; on Generate run the request on a worker, then place the result (media.generate)."""
    if window.job:
        window.statusBar().showMessage("Wait for the current job before generating a picture.")
        return
    generator = generator_for(window)
    dialog = GenerateDialog(window, generator, selected_draft(window, generator))
    if dialog.exec() != QDialog.DialogCode.Accepted or not dialog.choice:
        return
    choice = dict(dialog.choice)
    place = bool(choice.pop("place", True))
    project_id, at_ms = window.editor.project.id, int(window.playhead_ms())

    def work(cancel, _progress):
        return generator.run(project_id, cancel=cancel, name="", **choice)

    def done(result) -> None:
        try:
            placed = window.editor.generate_media(library_id=result["library_id"], at_ms=at_ms, place=place)
        except ValueError as error:
            window.statusBar().showMessage(f"The generated {result['kind']} is in the asset library but was not "
                                           f"placed: {error}")
            return
        what = "picture" if result["kind"] == "image" else "video"
        where = "its clips now use it" if placed.get("switched") else (
            "placed at the playhead" if placed.get("clip_id") else "added to the Media Bin")
        window.statusBar().showMessage(f"Generated {what} ({result['quality']}, {result['model']}, "
                                       f"{ai_budget.usd(result['usd'])}): {where}. It is marked AI-made for "
                                       "publishing.")

    window._start_job(work, done, "Generating with Gemini", "generate")


__all__ = ["GenerateDialog", "LEAVES", "generator_for", "open_for_window", "selected_draft"]
