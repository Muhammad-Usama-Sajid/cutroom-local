"""The Template Studio panel (PySide6): the docked workspace panel of the extension.

Top to bottom: the description box; the model chooser (the app's providers, with Template Studio's own choice);
Generate / Copy Prompt / Upload Answer... / Save Selection as Template...; the preview picture (Cutroom's own
renderer, the middle frame of the instance); the validation and round log; the feedback box with Refine; the name
and use_when boxes with Approve and Save, and "Insert into the sequence after saving".

Every long step (asking a model, rendering a preview, saving) runs through ``api.run_job`` on a worker thread, so
the window never freezes; only the finished result touches the widgets, on the UI thread. Project edits (the
insert) run on the UI thread through the command layer.
"""

from __future__ import annotations

from pathlib import Path
import time

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout,
                               QInputDialog, QLabel, QLineEdit, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget)

TASK = "template-studio"
PLACEHOLDER = ("Describe the template, for example: \"steps 1-4 on a wave curve over a gradient; at each step a "
               "picture pops up with text below and the camera moves forward\"")


def selected_clip_ids(api, project) -> list:
    """The timeline selection when the host offers one (``api.selected_clip_ids()``); otherwise every clip of the
    sequence, so Save Selection still works on a sequence that holds only the layers to save."""
    getter = getattr(api, "selected_clip_ids", None)
    ids = []
    if callable(getter):
        try:
            ids = [str(ident) for ident in (getter() or [])]
        except ValueError:
            ids = []
    if not ids and project is not None:
        clips = project.get("clips", []) if isinstance(project, dict) else getattr(project, "clips", [])
        ids = [str(clip["id"] if isinstance(clip, dict) else clip.id) for clip in clips]
    return ids


class TemplateStudioPanel(QWidget):
    """The panel; ``studio`` is a studio.Studio built on the same api."""

    def __init__(self, api, studio, parent=None):
        super().__init__(parent)
        self.api = api
        self.studio = studio
        self.result = None          # studio.Result of the latest step
        self.description_used = ""  # The description the current template came from (refine keeps it)
        self.saved_id = ""
        self.setAccessibleName("Template Studio")
        layout = QVBoxLayout(self)

        self.description = QPlainTextEdit()
        self.description.setPlaceholderText(PLACEHOLDER)
        self.description.setAccessibleName("Template description")
        self.description.setMaximumHeight(90)
        layout.addWidget(self.description)

        model_row = QHBoxLayout()
        model_row.addWidget(QLabel("Model"))
        self.models = QComboBox()
        self.models.setAccessibleName("Template Studio model")
        self.models.setToolTip("Cutroom's model providers and stored keys; this choice is Template Studio's own "
                               "(Auto Edit keeps its own). A paid provider asks once before anything leaves the PC.")
        model_row.addWidget(self.models, 1)
        layout.addLayout(model_row)
        self._fill_models()
        self.models.currentIndexChanged.connect(self._model_chosen)

        buttons = QHBoxLayout()
        self.generate_button = QPushButton("Generate")
        self.generate_button.setToolTip("Ask the chosen model for the template; problems go back to it for up to "
                                        "three correction rounds.")
        self.generate_button.clicked.connect(self.generate)
        self.copy_button = QPushButton("Copy Prompt")
        self.copy_button.setToolTip("Copy a prompt with the format, two examples and your description for ChatGPT, "
                                    "Claude, Gemini or any chatbot; then Upload Answer.")
        self.copy_button.clicked.connect(self.copy_prompt)
        self.upload_button = QPushButton("Upload Answer...")
        self.upload_button.clicked.connect(self.upload)
        self.selection_button = QPushButton("Save Selection as Template...")
        self.selection_button.setToolTip("The selected layers become a template; their texts, colours, fonts, "
                                         "pictures and the duration become its parameters.")
        self.selection_button.clicked.connect(self.save_selection)
        for button in (self.generate_button, self.copy_button, self.upload_button, self.selection_button):
            buttons.addWidget(button)
        layout.addLayout(buttons)

        self.preview = QLabel("No preview yet.")
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setMinimumHeight(160)
        self.preview.setAccessibleName("Template preview")
        self.preview.setStyleSheet("background: #15181d; color: #9aa3ad; border: 1px solid #2a2f37;")
        layout.addWidget(self.preview)

        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumHeight(130)
        self.log.setAccessibleName("Template Studio log")
        self.log.setPlaceholderText("Validation and correction rounds appear here.")
        layout.addWidget(self.log)

        feedback_row = QHBoxLayout()
        self.feedback = QLineEdit()
        self.feedback.setPlaceholderText("Feedback in words, for example \"make the title bigger and blue\"")
        self.feedback.setAccessibleName("Feedback")
        self.refine_button = QPushButton("Refine")
        self.refine_button.clicked.connect(self.refine)
        self.feedback.returnPressed.connect(self.refine)
        feedback_row.addWidget(self.feedback, 1)
        feedback_row.addWidget(self.refine_button)
        layout.addLayout(feedback_row)

        approve_box = QGroupBox("Approve")
        form = QFormLayout(approve_box)
        self.name = QLineEdit()
        self.name.setAccessibleName("Template name")
        self.use_when = QLineEdit()
        self.use_when.setAccessibleName("Use when")
        self.use_when.setToolTip("What the template is for, in plain words: Auto Edit's planner reads it.")
        self.insert_after = QCheckBox("Insert into the sequence after saving")
        self.approve_button = QPushButton("Approve and Save")
        self.approve_button.clicked.connect(self.approve)
        form.addRow("Name", self.name)
        form.addRow("Use when", self.use_when)
        form.addRow("", self.insert_after)
        form.addRow("", self.approve_button)
        layout.addWidget(approve_box)

        self.status = QLabel("")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self._show_result(None)

    # -- models ------------------------------------------------------------------------------
    def _fill_models(self) -> None:
        self.models.blockSignals(True)
        self.models.clear()
        current = ""
        try:
            current = (self.api.providers.choice(TASK) or {}).get("provider", "")
            providers = self.api.providers.list()
        except ValueError as error:
            providers = []
            self.status.setText(str(error))
        for info in providers:
            title = str(info.get("title", info.get("id", "")))
            notes = []
            if info.get("leaves_pc"):
                notes.append("leaves the PC")
            if not info.get("configured"):
                notes.append("not configured")
            self.models.addItem(f"{title} ({', '.join(notes)})" if notes else title, info.get("id"))
        index = self.models.findData(current) if current else -1
        if index >= 0:
            self.models.setCurrentIndex(index)
        self.models.blockSignals(False)

    def _model_chosen(self, _index) -> None:
        provider_id = self.models.currentData()
        if provider_id:
            try:
                self.api.providers.choose(TASK, provider_id)
            except ValueError as error:
                self.status.setText(str(error))

    # -- running work ----------------------------------------------------------------------------
    def _busy(self, busy: bool) -> None:
        for button in (self.generate_button, self.upload_button, self.selection_button, self.refine_button,
                       self.approve_button):
            button.setEnabled(not busy)
        if not busy:
            self._show_result(self.result)

    def _run(self, label: str, work, done) -> None:
        self._busy(True)
        self.status.setText(f"{label}...")

        def finished(result):
            self._busy(False)
            done(result)

        def failed(message):
            self._busy(False)
            self.status.setText(f"{label} failed: {message}")
            self._append_log(f"{label} failed: {message}")

        try:
            self.api.run_job(work, finished, failed, label=label)
        except ValueError as error:
            failed(str(error))

    def _append_log(self, text: str) -> None:
        self.log.appendPlainText(text)

    def _render(self, result, *, vision=None, provider=None, description: str = "", progress=None, cancel=None):
        """Render the preview into the extension's data folder (on the worker thread). With a vision model
        (``vision``, made on the UI thread) it looks at the preview once; problems it sees go back to the text
        model (``provider``) as one refinement, whose preview is shown instead when it is valid. Returns the result
        to show."""
        if result is None or result.problems:
            return result
        out = Path(self.api.data_dir) / "previews" / f"preview-{int(time.time() * 1000)}.png"
        try:
            result.preview = self.studio.preview(result.template, out)
        except ValueError as error:
            result.log.append(f"Preview could not be rendered: {error}")
            return result
        # Plan v2 B6 (row 10): the fixed-rule self-check runs with or without a vision model.
        checked = self.studio.layout_review(result.template)
        result.log.append("Self-check: " + (" ".join(checked) if checked else "safe area, text size, contrast, "
                                            "overlaps and fonts are fine."))
        result.remarks = list(checked)
        seen = self.studio.vision_review(result.template, result.preview, provider=vision)
        # The model is asked to fix things only when a vision model looked (one refinement, as before); without
        # one the self-check's remarks stay in the log for the owner's Refine.
        if not seen or provider is None:
            return result
        remarks = checked + seen
        result.log.append("The vision model saw: " + " ".join(seen))
        if progress:
            progress("Fixing what the vision model saw...")
        try:
            fixed = self.studio.refine(result.template, "Fix what is visible in the preview: " + " ".join(remarks),
                                       description=description, provider=provider, cancel=cancel)
        except ValueError as error:
            result.log.append(f"The fix could not be made ({error}); the first version is shown.")
            return result
        if fixed.problems:
            result.log.append("The fix did not validate; the first version is shown.")
            return result
        try:
            fixed.preview = self.studio.preview(fixed.template, out.with_name(out.stem + "-fixed.png"))
        except ValueError as error:
            result.log.append(f"The fixed preview could not be rendered ({error}); the first version is shown.")
            return result
        fixed.log = result.log + ["Fixed what the vision model saw."] + fixed.log
        return fixed

    # -- showing a result -------------------------------------------------------------------------
    def _show_result(self, result) -> None:
        self.result = result
        has_template = result is not None and isinstance(result.template, dict) and bool(result.template)
        valid = has_template and not result.problems
        self.refine_button.setEnabled(has_template)
        self.approve_button.setEnabled(valid)
        if result is None:
            return
        self.log.setPlainText("\n".join(result.log))
        if result.preview and Path(result.preview).is_file():
            pixmap = QPixmap(str(result.preview))
            if not pixmap.isNull():
                self.preview.setPixmap(pixmap.scaledToHeight(min(270, max(120, self.preview.height())),
                                                             Qt.TransformationMode.SmoothTransformation))
        elif has_template:
            self.preview.setPixmap(QPixmap())
            self.preview.setText("No preview (the template has problems)." if result.problems else "No preview.")
        if has_template:
            self.name.setText(str(result.template.get("name", "")))
            self.use_when.setText(str(result.template.get("use_when", "")))
        if valid and getattr(result, "remarks", None):
            self.status.setText(f"The template is valid; the self-check has {len(result.remarks)} remark(s) in the "
                                "log. Refine to fix them, or approve.")
        elif valid:
            self.status.setText("The template passed every check. Look at the preview, refine in words, or approve.")
        elif has_template:
            self.status.setText(f"{len(result.problems)} problem(s): see the log. Refine, or upload a corrected file.")
        else:
            self.status.setText("; ".join(result.problems) if result.problems else "")

    # -- the four ways -----------------------------------------------------------------------------
    def generate(self) -> None:
        description = self.description.toPlainText().strip()
        if not description:
            self.status.setText("Describe the template first.")
            return
        self.description_used = description
        provider = self._provider()
        if provider is None:
            return
        vision = self.studio.vision_provider()  # Here, on the UI thread: a paid model asks its frames notice.

        def work(cancel, progress):
            result = self.studio.generate(description, provider=provider, progress=progress, cancel=cancel)
            return self._render(result, vision=vision, provider=provider, description=description,
                                progress=progress, cancel=cancel)

        self._run("Generating the template", work, self._show_result)

    def _provider(self):
        """The chosen provider, made on the UI thread: a paid provider's consent question is a dialog, and the
        local model's server starts later, inside the job."""
        try:
            return self.studio.provider()
        except ValueError as error:
            self.status.setText(str(error))
            self._append_log(f"Model: {error}")
            return None

    def copy_prompt(self) -> None:
        description = self.description.toPlainText().strip() or "(describe the template here)"
        try:
            text = self.studio.copy_prompt(description)
        except ValueError as error:
            self.status.setText(str(error))
            return
        QApplication.clipboard().setText(text)
        self.status.setText("Prompt copied. Paste it into ChatGPT, Claude or Gemini, save the answer as a .json "
                            "file and use Upload Answer.")

    def upload(self, path: str | None = None) -> None:
        if not path:
            path, _filter = QFileDialog.getOpenFileName(self, "Upload the model's answer", "", "JSON (*.json)")
        if not path:
            return

        def work(cancel, progress):
            progress("Checking the file...")
            result = self.studio.upload(path)
            self._render(result)
            return result

        self._run("Checking the uploaded answer", work, self._show_result)

    def save_selection(self, name: str | None = None) -> None:
        try:
            project = self.api.project_snapshot()
        except ValueError as error:
            self.status.setText(str(error))
            return
        ids = selected_clip_ids(self.api, project)
        if not ids:
            self.status.setText("Select one or more layers on the timeline first.")
            return
        if name is None:
            name, accepted = QInputDialog.getText(self, "Save Selection as Template", "Template name:",
                                                  text=f"Template {time.strftime('%H:%M')}")
            if not accepted or not name.strip():
                return

        def work(cancel, progress):
            progress("Building the template from the selection...")
            result = self.studio.from_selection(project, ids, name=name)
            self._render(result)
            return result

        self._run("Saving the selection as a template", work, self._show_result)

    def refine(self) -> None:
        feedback = self.feedback.text().strip()
        if self.result is None or not self.result.template:
            self.status.setText("Generate or upload a template first.")
            return
        if not feedback:
            self.status.setText("Say what to change first.")
            return
        template = self.result.template
        description = self.description_used or self.description.toPlainText().strip()
        provider = self._provider()
        if provider is None:
            return

        def work(cancel, progress):
            result = self.studio.refine(template, feedback, description=description, provider=provider,
                                        progress=progress, cancel=cancel)
            self._render(result)
            return result

        self.feedback.clear()
        self._run("Refining the template", work, self._show_result)

    # -- approval ------------------------------------------------------------------------------------
    def approve(self) -> None:
        if self.result is None or self.result.problems or not self.result.template:
            self.status.setText("Only a template that passed every check can be saved.")
            return
        result = self.result
        name, use_when = self.name.text().strip(), self.use_when.text().strip()
        insert = self.insert_after.isChecked()

        def work(cancel, progress):
            progress("Saving into the library...")
            return self.studio.approve(result.template, name=name, use_when=use_when, preview=result.preview,
                                       assets=result.assets)

        def done(template_id):
            self.saved_id = str(template_id)
            self._append_log(f"Saved to the library as {template_id}.")
            self.status.setText(f"Saved '{name or result.template.get('name', '')}' to the library.")
            if insert:
                try:
                    self.studio.insert(self.saved_id)
                    self.status.setText(self.status.text() + " Inserted at the playhead.")
                except ValueError as error:
                    self.status.setText(f"Saved, but the insert failed: {error}")

        self._run("Approving the template", work, done)
