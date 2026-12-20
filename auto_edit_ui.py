"""Auto Edit dialogs (order of work step 9): the plan review and the model settings.

Plan review (Continue Build Instructions section 2, "Review that is fast"): proposals grouped by type (cuts,
captions, graphics, zooms and motion, sound, ...), the least certain first, each with its reason; a step that
failed its check is shown but cannot be ticked; a new tool's proposals start unticked (trial mode). A revision in
words ("make the intro faster") asks the model for a revised plan. Apply puts the ticked proposals into a NEW
sequence as one undo step.

Model settings: which provider and model plan the edits (offline first), its address, the key of a paid provider
(stored encrypted) and a Test button that lists the models the provider offers; and, optional, the vision model
(step 14, docs/PHASE_B_VISION.md section 2): the default for this PC, none, Qwen3-VL on this PC, or the provider
above with a model that sees. consent_dialog asks the one-time notice before text or frames leave the PC. Its
Advanced part (owner's decision X7): the open video's Local / Paid / Mixed mode, its budget in US dollars, what it
spent, "Use this every time", and the video's title and caption languages (R14).

Local / Paid / Mixed (ai_budget): VideoModeDialog (ask_video_mode) is asked once per video at its first Auto Edit
action - with ``languages``, the same question asks the title and caption languages (R14; LanguageRow);
OverBudgetDialog (ask_over_budget) stops before a paid request that could pass the video's budget.

Complete Edit's start question (decision P12): FinishChoiceDialog (ask_finish_choice) - Preview First or Direct
Final Export, neither preselected, asked every time. With a ``summary`` (job_estimate.JobSummary; R46, decision 55)
the same question first says what will run, the time it may take on this PC and the AI it uses, so the owner
approves the heavy job once; "Do not show this summary again" hides that part later (not the question).
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox,
                               QFormLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QMessageBox, QPushButton, QRadioButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout,
                               QWidget)

import command_layer
import ui_kit
from ai_budget import (DEFAULT_BUDGET_USD, LANGUAGES, MAX_BUDGET_USD, MODE_TITLES, MODE_WORDS, MODES,
                       default_languages, usd)
from ai_providers import NO_MODEL, PROVIDERS, WHAT_LEAVES, WHAT_LEAVES_FRAMES, ask_consent, model_can_see
from auto_plan import BEAT_TITLES, GOALS, Plan

VISION_MODELS = ("qwen3-vl-2b", "qwen3-vl-4b")  # Cutroom's own vision models (ai_local.MODELS).


def local_install() -> dict | None:
    """The local model Set Up Local AI installed (ai_local.configured_install): read only once the window or the
    command line configured its data folder, so a dialog a test shows never reads the owner's folder."""
    import ai_local
    return ai_local.configured_install()


VISION_USE = ("Optional. A vision model looks at frames of the video: it describes the shots (so footage can be "
              "searched by what is in it), helps the self-check keep captions and titles off faces, and gives an "
              "opinion on thumbnail frames. Without one, Cutroom's face and scene detectors on this PC do this work.")


def consent_dialog(parent, settings, provider_id: str, what: str = "text") -> bool:
    """The one-time notice before ``what`` ("text" or "frames") goes to a paid provider, as a Yes / No question
    (ai_providers.ask_consent: asked once per provider and kind; No sends nothing)."""
    def ask(title: str, question: str) -> bool:
        answer = QMessageBox.question(parent, title, question,
                                      QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                      QMessageBox.StandardButton.No)
        return answer == QMessageBox.StandardButton.Yes
    return ask_consent(settings, provider_id, ask, what)


def _budget_box(value: float) -> QDoubleSpinBox:
    box = QDoubleSpinBox()
    box.setRange(0.0, MAX_BUDGET_USD)
    box.setDecimals(2)
    box.setSingleStep(0.50)
    box.setPrefix("$ ")
    box.setValue(float(value))
    box.setAccessibleName("Budget for this video in US dollars")
    return box


LANGUAGE_NOTE = ("Quran verses always keep their verified Arabic text and the Kanzul Iman translation. They are "
                 "never machine-translated.")


class LanguageRow(QWidget):
    """One tick box per language (ai_budget.LANGUAGES), in the order they were ticked: the first is the main one.
    The last ticked box cannot be unticked, so at least one language is always chosen."""

    def __init__(self, what: str, codes, parent=None):
        super().__init__(parent)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        self._order = [code for code in codes if code in LANGUAGES] or list(default_languages()["title"])
        self.boxes: dict[str, QCheckBox] = {}
        for code, name in LANGUAGES.items():
            box = QCheckBox(name)
            box.setAccessibleName(f"{what} in {name}")
            box.setChecked(code in self._order)
            box.toggled.connect(lambda on, key=code: self._toggled(key, on))
            self.boxes[code] = box
            row.addWidget(box)
        row.addStretch(1)

    def _toggled(self, code: str, on: bool) -> None:
        if on and code not in self._order:
            self._order.append(code)
        elif not on and code in self._order:
            if len(self._order) == 1:
                self.boxes[code].setChecked(True)  # At least one language stays chosen.
                return
            self._order.remove(code)

    def codes(self) -> list[str]:
        return list(self._order)


class VideoModeDialog(QDialog):
    """Asked once per video, at its first Auto Edit action (owner's decision X7): Local, Paid or Mixed, the
    video's budget in US dollars, and "Use this every time". ``paid_title``: the paid provider that would be used
    (None: none is connected, so only Local can be chosen). ``languages`` ({"title": [codes], "caption": [codes]},
    the defaults to show): the same question also asks the languages of the video's titles and captions (the
    owner's answer R14); None leaves them out."""

    def __init__(self, paid_title: str | None, parent=None, *, mode: str = "mixed",
                 budget: float = DEFAULT_BUDGET_USD, every_time: bool = False, languages: dict | None = None):
        super().__init__(parent)
        self.setWindowTitle("Auto Edit - AI for This Video")
        self.setMinimumWidth(500)
        layout = QVBoxLayout(self)
        intro = QLabel("Which AI should work on this video? You choose once per video; Auto Edit > Model Settings > "
                       "Advanced changes it later.")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        self.group = QButtonGroup(self)
        self.buttons: dict[str, QRadioButton] = {}
        for key in MODES:
            button = QRadioButton(MODE_WORDS[key])
            button.setAccessibleName(MODE_TITLES[key])
            if key != "local" and paid_title is None:
                button.setEnabled(False)
            self.group.addButton(button)
            self.buttons[key] = button
            layout.addWidget(button)
        paid = QLabel(f"The paid AI: {paid_title}, with your key. Each paid request is estimated first and counted; "
                      "Cutroom stops and asks you before it could pass the budget." if paid_title else
                      "No paid AI is connected (Auto Edit > Model Settings takes a key), so this video uses the AI on "
                      "this PC.")
        paid.setWordWrap(True)
        paid.setProperty("role", "caption")
        layout.addWidget(paid)
        form = QFormLayout()
        self.budget = _budget_box(budget)
        form.addRow("Budget for this video", self.budget)
        layout.addLayout(form)
        self.title_languages = self.caption_languages = None
        if languages is not None:
            box = QGroupBox("Languages of this video")
            rows = QFormLayout(box)
            self.title_languages = LanguageRow("Titles", languages.get("title") or ())
            self.caption_languages = LanguageRow("Captions", languages.get("caption") or ())
            rows.addRow("Titles", self.title_languages)
            rows.addRow("Captions", self.caption_languages)
            note = QLabel("The first one ticked is the main language; the others are made as translations. "
                          + LANGUAGE_NOTE)
            note.setWordWrap(True)
            note.setProperty("role", "caption")
            rows.addRow(note)
            layout.addWidget(box)
        self.every_time = QCheckBox("Use this every time (new videos are not asked)")
        self.every_time.setChecked(every_time)
        layout.addWidget(self.every_time)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Start")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        start = mode if mode in MODES and self.buttons[mode].isEnabled() else "local"
        self.buttons[start].setChecked(True)
        self.group.buttonToggled.connect(lambda *_args: self._changed())
        self._changed()

    def _changed(self) -> None:
        self.budget.setEnabled(self.mode() != "local")

    def mode(self) -> str:
        return next(key for key, button in self.buttons.items() if button.isChecked())

    def values(self) -> tuple[str, float, bool]:
        return self.mode(), round(self.budget.value(), 2), self.every_time.isChecked()

    def languages(self) -> dict | None:
        """{"title": [codes], "caption": [codes]} as ticked (the first is the main one); None when not asked."""
        if self.title_languages is None:
            return None
        return {"title": self.title_languages.codes(), "caption": self.caption_languages.codes()}


def ask_video_mode(parent, paid_title: str | None, budget: float = DEFAULT_BUDGET_USD, *,
                   languages: dict | None = None):
    """(mode, budget in dollars, use every time), or None when the owner cancelled (nothing is started). With
    ``languages`` (the defaults to show, R14) the same question asks the title and caption languages too, and the
    answer has a fourth part: {"title": [codes], "caption": [codes]}."""
    dialog = VideoModeDialog(paid_title, parent, budget=budget, languages=languages)
    if not dialog.exec():
        return None
    chosen = dialog.languages()
    return dialog.values() if chosen is None else (*dialog.values(), chosen)


FINISH_CHOICES = {  # Short and plain (the owner did not understand the longer words, 14 November).
    "preview": ("Preview First", "Cutroom edits the video. You watch it first. You export it later."),
    "export": ("Direct Final Export", "Cutroom edits the video and makes the final video file at once."),
}
FINISH_QUESTION = "Cutroom will edit this video now. What should happen after the edit?"
FINISH_NOTE = "Before the edit Cutroom saves a copy you can go back to. Ctrl+Z also undoes the edit."
SUMMARY_TITLE = "What will run"
SUMMARY_HIDE = "Do not show this summary again"
INSTRUCTION_LABEL = "How should Cutroom edit it? (optional, English or Urdu)"
INSTRUCTION_EXAMPLE = "For example: edit with motion graphics, warm, for Shorts"
INSTRUCTION_EMPTY = "Empty: Cutroom chooses the style from the video."


class FinishChoice(str):
    """The start question's answer ("preview" / "export") carrying the owner's words (``instruction``)."""
    instruction = ""

    def __new__(cls, value: str, instruction: str = ""):
        made = super().__new__(cls, value)
        made.instruction = " ".join(str(instruction or "").split())
        return made


class FinishChoiceDialog(QDialog):
    """Asked at the start of every Complete Edit (the owner's decision P12), after the AI-for-this-video question
    when that one is asked: Preview First or Direct Final Export. Neither is preselected - no button is the default,
    so Enter chooses nothing - and nothing is remembered. Cancel (or Escape) starts nothing. ``choice``: "preview",
    "export" or None. ``summary`` (job_estimate.JobSummary, R46): shown above the question - the job's parts with
    their times, the AI it uses - with the "do not show again" tick (``hide_summary``)."""

    def __init__(self, parent=None, summary=None, start=None):
        super().__init__(parent)
        self.setWindowTitle("Complete Edit - After the Edit")
        self.setMinimumWidth(520)
        self.choice: str | None = None
        layout = QVBoxLayout(self)
        self.summary_label = self.hide_summary = None
        if summary is not None:
            box = QGroupBox(SUMMARY_TITLE)
            rows = QVBoxLayout(box)
            self.summary_label = QLabel(summary.text())
            self.summary_label.setWordWrap(True)
            self.summary_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            rows.addWidget(self.summary_label)
            self.hide_summary = QCheckBox(SUMMARY_HIDE)
            self.hide_summary.setAccessibleName(SUMMARY_HIDE)
            rows.addWidget(self.hide_summary)
            layout.addWidget(box)
        # The owner's instruction (request 103): optional; one-click choices; his last words for this kind of video
        # are filled in (``start``: {"words": remembered words or None, "auto": what an empty line does}); read by
        # rules as he types and said back in one sentence.
        import edit_brief
        start = start or {}
        self.empty_words = str(start.get("auto") or INSTRUCTION_EMPTY)
        layout.addWidget(QLabel(INSTRUCTION_LABEL))
        quick = QHBoxLayout()
        self.quick_buttons: dict[str, QPushButton] = {}
        taught = [(str(item.get("name") or ""), str(item.get("name") or "")) for item in start.get("taught") or ()
                  if isinstance(item, dict) and item.get("name")]  # The owner's own taught styles (TEACH).
        for label, words in [*edit_brief.QUICK_CHOICES, *taught]:
            words = " ".join(words.split()).casefold()
            button = QPushButton(label)
            button.setCheckable(True)
            button.setAutoDefault(False)
            button.setToolTip(f"Put \"{words}\" in the line.")
            button.clicked.connect(lambda _checked=False, words=words: self.instruction.setText(words))
            self.quick_buttons[words] = button
            quick.addWidget(button)
        quick.addStretch()
        layout.addLayout(quick)
        self.instruction = QLineEdit()
        self.instruction.setPlaceholderText(INSTRUCTION_EXAMPLE)
        self.instruction.setAccessibleName(INSTRUCTION_LABEL)
        self.instruction.setClearButtonEnabled(True)
        layout.addWidget(self.instruction)
        self.instruction_said = ui_kit.hint(self.empty_words)
        self.instruction_said.setWordWrap(True)
        layout.addWidget(self.instruction_said)
        self.instruction.textChanged.connect(self._said)
        if start.get("words"):
            self.instruction.setText(str(start["words"]))  # His last choice for this kind of video.
        intro = QLabel(FINISH_QUESTION)
        intro.setWordWrap(True)
        layout.addWidget(intro)
        self.choice_buttons: dict[str, QPushButton] = {}
        form = QFormLayout()
        for key, (label, words) in FINISH_CHOICES.items():
            button = QPushButton(label)
            button.setAutoDefault(False)
            button.setDefault(False)
            button.setToolTip(words)
            button.setAccessibleName(label)
            button.clicked.connect(lambda _checked=False, key=key: self._choose(key))
            self.choice_buttons[key] = button
            form.addRow(button, ui_kit.hint(words))
        layout.addLayout(form)
        layout.addWidget(ui_kit.hint(FINISH_NOTE))
        row = QHBoxLayout()
        row.addStretch()
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.setAutoDefault(False)
        self.cancel_button.clicked.connect(self.reject)
        row.addWidget(self.cancel_button)
        layout.addLayout(row)
        self.cancel_button.setFocus()  # The keyboard starts on Cancel: Space or Enter never picks a finish.

    def _said(self, text: str) -> None:
        import edit_brief
        self.instruction_said.setText(edit_brief.describe(edit_brief.parse_instruction(text)) or self.empty_words)
        plain = " ".join(text.split()).casefold()
        for words, button in self.quick_buttons.items():
            button.setChecked(words == plain)

    def _choose(self, key: str) -> None:
        self.choice = FinishChoice(key, self.instruction.text())
        self.accept()


def ask_finish_choice(parent, summary=None, *, hide=None, start=None) -> str | None:
    """Complete Edit's start question: "preview", "export", or None when the owner cancelled (nothing starts).
    ``summary``: the job's summary shown in the same question (R46); ``hide()`` is called when the owner ticked
    "Do not show this summary again" and started the job. The answer is a FinishChoice: its ``instruction`` holds
    the owner's words from the same question ("" when he wrote none). ``start``: the instruction line's
    remembered words and what an empty line does (FinishChoiceDialog)."""
    dialog = FinishChoiceDialog(parent, summary, start)
    choice = dialog.choice if dialog.exec() else None
    if choice is not None and hide is not None and dialog.hide_summary is not None and dialog.hide_summary.isChecked():
        hide()
    return choice


OLLAMA_OFFER = ("Ollama is running on this PC with {model}. It is much faster than Cutroom's own model. Use it for "
                "Auto Edit?")
OLLAMA_USE, OLLAMA_KEEP = "Use Ollama", "Keep Cutroom's Model"


def ask_use_ollama(parent, model: str) -> str | None:
    """The one-time offer (AutoEditController.offer_ollama): "ollama" (Use Ollama), "keep" (Keep Cutroom's Model),
    or None when the window was closed (this session plans with Ollama; asked again next session)."""
    box = QMessageBox(QMessageBox.Icon.Question, "Auto Edit - Faster AI", OLLAMA_OFFER.format(model=model),
                      QMessageBox.StandardButton.NoButton, parent)
    use = box.addButton(OLLAMA_USE, QMessageBox.ButtonRole.AcceptRole)
    keep = box.addButton(OLLAMA_KEEP, QMessageBox.ButtonRole.ActionRole)
    # Escape and the window's X are no answer (they chose Keep before, which was then remembered for good).
    later = box.addButton("Later", QMessageBox.ButtonRole.RejectRole)
    later.hide()
    box.setEscapeButton(later)
    box.setDefaultButton(use)
    box.exec()
    clicked = box.clickedButton()
    box.deleteLater()
    return "ollama" if clicked is use else "keep" if clicked is keep else None


class OverBudgetDialog(QDialog):
    """Before a paid request that could pass the video's budget (owner's decision X7 and P02: it pauses, never
    spends past it by itself): approve this one, raise the budget, switch this video to Local, or cancel."""

    def __init__(self, estimate, spent: float, budget: float, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Auto Edit - This Video's Budget")
        self.setMinimumWidth(480)
        self.answer: tuple[str, float | None] = ("cancel", None)
        layout = QVBoxLayout(self)
        title = PROVIDERS[estimate.provider].title if estimate.provider in PROVIDERS else estimate.provider
        text = (f"The next request to {title} ({estimate.model}) costs {estimate.words()}. This video has spent "
                f"{usd(spent)} of its {usd(budget)} budget, so it could pass the budget. Nothing has been sent yet.")
        if estimate.note:
            text += f"\n\n{estimate.note}"
        words = QLabel(text)
        words.setWordWrap(True)
        layout.addWidget(words)
        form = QFormLayout()
        self.budget = _budget_box(max(budget, round(spent + estimate.most_usd + 0.005, 2)))
        form.addRow("New budget", self.budget)
        layout.addLayout(form)
        buttons = QDialogButtonBox()
        choices = (("once", "Approve This One", "Send this one request; the budget stays as it is."),
                   ("raise", "Raise the Budget", "Keep the new budget above for this video, then go on."),
                   ("local", "Switch to Local", "This video uses only the AI on this PC from now on."),
                   ("cancel", "Cancel", "Stop here: nothing more is sent and nothing is changed."))
        self.choice_buttons = {}
        for key, label, tip in choices:
            role = (QDialogButtonBox.ButtonRole.RejectRole if key == "cancel"
                    else QDialogButtonBox.ButtonRole.ActionRole)
            button = buttons.addButton(label, role)
            button.setToolTip(tip)
            button.clicked.connect(lambda _checked=False, key=key: self._choose(key))
            self.choice_buttons[key] = button
        layout.addWidget(buttons)

    def _choose(self, key: str) -> None:
        self.answer = (key, round(self.budget.value(), 2) if key == "raise" else None)
        if key == "cancel":
            self.reject()
        else:
            self.accept()


def ask_over_budget(parent, estimate, spent: float, budget: float) -> tuple[str, float | None]:
    """The owner's answer before a request that could pass the budget: ("once" / "raise" / "local" / "cancel",
    the new budget for "raise")."""
    dialog = OverBudgetDialog(estimate, spent, budget, parent)
    dialog.exec()
    return dialog.answer


def parse_time(text: str) -> int:
    """A time the owner typed as milliseconds: "0:42", "1:02.5", "1:02:03", "42" or "42.5" (seconds). ValueError
    with a plain sentence otherwise."""
    words = str(text or "").strip().replace(",", ".")
    if not words:
        raise ValueError("Type a time such as 0:42 or 1:02.5.")
    parts = words.split(":")
    try:
        numbers = [float(part) for part in parts]
    except ValueError:
        raise ValueError(f"'{words}' is not a time. Type it as 0:42 or 1:02.5.") from None
    if len(numbers) > 3 or any(number < 0 for number in numbers):
        raise ValueError(f"'{words}' is not a time. Type it as 0:42 or 1:02.5.")
    seconds = 0.0
    for number in numbers:
        seconds = seconds * 60 + number
    return round(seconds * 1000)


def time_text(ms: int) -> str:
    """Milliseconds as m:ss.s (0:42.0)."""
    ms = max(0, int(ms))
    return f"{ms // 60000}:{ms % 60000 / 1000:04.1f}"


def notes_text(notes) -> str:
    """The owner's timestamped notes as lines for the model: "At 0:42: the cut is too early." ("" when none)."""
    lines = [f"At {time_text(at_ms)}: {text.strip().rstrip('.')}." for at_ms, text in notes if text.strip()]
    return "\n".join(lines)


def describe_args(args: dict, limit: int = 90) -> str:
    """A short, readable form of a step's arguments for the review list."""
    parts = []
    for key, value in args.items():
        if isinstance(value, str) and value.startswith("@"):
            value = {"@caption_template": "caption style", "@brand_kit": "Brand Kit"}.get(value, value[1:])
        elif key.endswith("_ms") and isinstance(value, (int, float)):
            value = f"{value / 1000:.2f} s"
        elif isinstance(value, list):
            value = f"{len(value)} items"
        elif isinstance(value, dict):
            value = "{...}"
        parts.append(f"{key.removesuffix('_ms')} {value}")
    text = ", ".join(parts)
    return text if len(text) <= limit else text[:limit - 1] + "..."


class PlanReviewDialog(QDialog):
    """Review an Auto Edit plan. reviseRequested(text) asks for a revised plan (the window calls set_plan).

    ``mode``: "apply" (OK applies the ticked proposals), "keep" (Vidu's step 4 Review: OK keeps the ticks for step 5
    Apply) or "after" (Auto Edit > What Changed and Why...: the latest AI edit, read-only - ticked where applied,
    every proposal with its reason; opened with show(), never exec(), so it blocks nothing).

    Timestamped revision notes (plan v2 B5, section 6.4 row 4): the owner writes notes tied to a time ("at 0:42 the
    cut is too early"); Revise Plan sends them with the words, the window keeps them in the feedback history the
    next round reads (agent_runtime.FeedbackHistory). ``playhead`` (a callable giving the timeline's playhead in
    ms) fills the time with At Playhead. Compare Revisions (compareRequested) opens the kept revisions as A/B pairs.
    The Beat column shows a story step's beat (hook, context, payoff, call to action; B5a)."""
    reviseRequested = Signal(str)
    compareRequested = Signal()
    reviewCutsRequested = Signal()  # "after": Review Cuts (Fast)... - the parent window's review_cuts when it has one.

    def __init__(self, plan: Plan, parent=None, *, mode: str = "apply", playhead=None):
        super().__init__(parent)
        self.mode = mode
        self.playhead = playhead
        self.setWindowTitle("Auto Edit - Review the Plan")
        self.resize(820, 680)
        layout = QVBoxLayout(self)
        self.heading = QLabel()
        self.heading.setWordWrap(True)
        self.heading.setStyleSheet("font-weight: 600;")
        layout.addWidget(self.heading)
        self.notes = QLabel()
        self.notes.setWordWrap(True)
        self.notes.setProperty("role", "caption")
        layout.addWidget(self.notes)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Proposal", "Sure", "Why", "Beat"])
        self.tree.setAccessibleName("Auto Edit proposals")
        self.tree.setColumnWidth(0, 330)
        self.tree.setColumnWidth(1, 60)
        self.tree.setColumnWidth(2, 260)
        self.tree.itemChanged.connect(lambda *_args: self._count())
        layout.addWidget(self.tree, 1)
        self.notes_group = self._build_notes()
        layout.addWidget(self.notes_group)
        revise = QHBoxLayout()
        self.revision = QLineEdit()
        self.revision.setPlaceholderText("Change the plan in words, for example \"keep the first minute as it is\"")
        self.revision.setAccessibleName("Revision in words")
        self.revise_button = QPushButton("Revise Plan")
        self.revise_button.clicked.connect(self._revise)
        self.revision.returnPressed.connect(self._revise)
        self.compare_button = QPushButton("Compare Revisions (A/B)...")
        self.compare_button.setToolTip("The plan's revisions side by side, two at a time, without saying which is "
                                       "which; your choice per pair is kept.")
        self.compare_button.clicked.connect(self.compareRequested.emit)
        revise.addWidget(self.revision, 1)
        revise.addWidget(self.revise_button)
        revise.addWidget(self.compare_button)
        layout.addLayout(revise)
        buttons = QDialogButtonBox()
        self.apply_button = buttons.addButton("Apply", QDialogButtonBox.ButtonRole.AcceptRole)
        cancel = buttons.addButton(QDialogButtonBox.StandardButton.Cancel)
        if mode == "after":
            # Read-only: the edit is applied (Ctrl+Z or Restore AI Checkpoint... take it back), so no tick, no
            # revision and no apply here - only Close.
            self.apply_button.hide()
            cancel.setText("Close")
            for widget in (self.revision, self.revise_button, self.compare_button, self.notes_group):
                widget.hide()
            # Plan v2 Phase C "Review player": hear the applied edit's cuts at once (the window's review_cuts).
            self.review_cuts_button = buttons.addButton("Review Cuts (Fast)...", QDialogButtonBox.ButtonRole.ActionRole)
            self.review_cuts_button.setToolTip("Play every cut at full speed from the source files, with the "
                                               "reason at each cut. Effects and titles are not shown.")
            self.review_cuts_button.clicked.connect(self.reviewCutsRequested.emit)
            review = getattr(parent, "review_cuts", None)
            if callable(review):
                self.reviewCutsRequested.connect(review)
            else:
                self.review_cuts_button.hide()
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.plan = plan
        self.set_plan(plan)

    # -- timestamped revision notes (B5, row 4)
    def _build_notes(self) -> QGroupBox:
        group = QGroupBox("Notes at a time (sent with Revise Plan and kept for the next rounds)")
        column = QVBoxLayout(group)
        row = QHBoxLayout()
        self.note_time = QLineEdit()
        self.note_time.setPlaceholderText("0:42")
        self.note_time.setMaximumWidth(90)
        self.note_time.setAccessibleName("Note time")
        row.addWidget(self.note_time)
        self.playhead_button = QPushButton("At Playhead")
        self.playhead_button.clicked.connect(self._use_playhead)
        self.playhead_button.setVisible(callable(self.playhead))
        row.addWidget(self.playhead_button)
        self.note_text = QLineEdit()
        self.note_text.setPlaceholderText("What to change there, for example \"the cut is too early\"")
        self.note_text.setAccessibleName("Note text")
        self.note_text.returnPressed.connect(self._add_note_clicked)
        row.addWidget(self.note_text, 1)
        self.add_note_button = QPushButton("Add Note")
        self.add_note_button.clicked.connect(self._add_note_clicked)
        row.addWidget(self.add_note_button)
        self.remove_note_button = QPushButton("Remove Note")
        self.remove_note_button.clicked.connect(self._remove_note)
        row.addWidget(self.remove_note_button)
        column.addLayout(row)
        self.notes_list = QListWidget()
        self.notes_list.setAccessibleName("Notes at a time")
        self.notes_list.setMaximumHeight(96)
        column.addWidget(self.notes_list)
        self.notes_feedback = ui_kit.caption("")
        column.addWidget(self.notes_feedback)
        return group

    def _use_playhead(self) -> None:
        if callable(self.playhead):
            try:
                self.note_time.setText(time_text(int(self.playhead())))
            except (TypeError, ValueError):
                pass

    def _add_note_clicked(self) -> None:
        try:
            at_ms = parse_time(self.note_time.text())
        except ValueError as error:
            self.notes_feedback.setText(str(error))
            return
        text = self.note_text.text().strip()
        if not text:
            self.notes_feedback.setText("Write what to change at that time.")
            return
        self.add_note(at_ms, text)
        self.note_text.clear()
        self.notes_feedback.setText("")

    def add_note(self, at_ms: int, text: str) -> None:
        """One note tied to a time (ms)."""
        item = QListWidgetItem(f"At {time_text(at_ms)}: {text.strip()}")
        item.setData(Qt.ItemDataRole.UserRole, (int(at_ms), text.strip()))
        self.notes_list.addItem(item)

    def _remove_note(self) -> None:
        row = self.notes_list.currentRow()
        if row >= 0:
            self.notes_list.takeItem(row)

    def revision_notes(self) -> list[tuple[int, str]]:
        """The notes as [(ms, text)], in the order written."""
        return [self.notes_list.item(row).data(Qt.ItemDataRole.UserRole) for row in range(self.notes_list.count())]

    def revision_request(self) -> str:
        """The words and the notes together, as the model gets them ("" when there is nothing)."""
        parts = []
        words = self.revision.text().strip()
        if words:
            parts.append(words)
        notes = notes_text(self.revision_notes())
        if notes:
            parts.append("Notes at these times of the sequence:\n" + notes)
        return "\n".join(parts)

    def set_plan(self, plan: Plan) -> None:
        self.plan = plan
        title = GOALS.get(plan.goal, (plan.goal,))[0]
        source = f"{plan.provider} {plan.model}".strip()
        self.heading.setText(f"{title}: {plan.summary or 'no summary'}" + (f"  ({source})" if source else ""))
        notes = list(plan.notes)
        if self.mode == "after":
            notes.append("The least certain proposals are first. Ticked: applied; unticked: left out (not sure "
                         "enough, or it failed a check). Ctrl+Z undoes the whole AI edit.")
        else:
            notes.append("The least certain proposals are first. Untick what you do not want; nothing changes until "
                         "you apply.")
        if any(step.new_tool for step in plan.steps):
            notes.append("Proposals marked \"new tool\" use a command Auto Edit has not used with you yet: they "
                         "start unticked.")
        self.notes.setText(" ".join(notes))
        self.tree.blockSignals(True)
        self.tree.clear()
        groups: dict[str, QTreeWidgetItem] = {}
        order = sorted(range(len(plan.steps)), key=lambda i: (plan.steps[i].error == "", plan.steps[i].confidence))
        for index in order:
            step = plan.steps[index]
            group = groups.get(step.group)
            if group is None:
                group = QTreeWidgetItem([step.group, "", ""])
                group.setFlags(group.flags() & ~Qt.ItemFlag.ItemIsSelectable)
                self.tree.addTopLevelItem(group)
                groups[step.group] = group
            spec = command_layer.REGISTRY.get(step.cmd)
            label = f"{spec.title if spec else step.cmd}: {describe_args(step.args)}"
            if step.new_tool:
                label = "[new tool] " + label
            why = step.error and f"Not applied - {step.error}" or step.reason
            beat = BEAT_TITLES.get(getattr(step, "beat", ""), "")
            item = QTreeWidgetItem([label, f"{round(step.confidence * 100)} %", why, beat])
            item.setData(0, Qt.ItemDataRole.UserRole, index)
            item.setToolTip(0, f"{step.cmd} {step.args}")
            item.setToolTip(2, why)
            if beat:
                item.setToolTip(3, f"The part of the story this step serves: {beat}.")
            if step.error:
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsUserCheckable & ~Qt.ItemFlag.ItemIsEnabled)
                item.setCheckState(0, Qt.CheckState.Unchecked)
            else:
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                ticked = not step.new_tool and step.confidence >= 0.35
                item.setCheckState(0, Qt.CheckState.Checked if ticked else Qt.CheckState.Unchecked)
            group.addChild(item)
        self.tree.expandAll()
        self.tree.blockSignals(False)
        self._count()

    def accepted_indexes(self) -> list[int]:
        """Ticked proposals, in the plan's order (the order they run in)."""
        chosen = []
        for g in range(self.tree.topLevelItemCount()):
            group = self.tree.topLevelItem(g)
            for c in range(group.childCount()):
                item = group.child(c)
                if item.checkState(0) == Qt.CheckState.Checked:
                    chosen.append(item.data(0, Qt.ItemDataRole.UserRole))
        return sorted(chosen)

    def set_ticked(self, indexes) -> None:
        """Tick exactly ``indexes`` (a reviewed selection, or what Complete Edit applied); failed steps stay off."""
        wanted = set(indexes)
        self.tree.blockSignals(True)
        for g in range(self.tree.topLevelItemCount()):
            group = self.tree.topLevelItem(g)
            for c in range(group.childCount()):
                item = group.child(c)
                if item.flags() & Qt.ItemFlag.ItemIsUserCheckable:
                    index = item.data(0, Qt.ItemDataRole.UserRole)
                    item.setCheckState(0, Qt.CheckState.Checked if index in wanted else Qt.CheckState.Unchecked)
                    if self.mode == "after":  # Shown, not changeable: the ticks say what was applied.
                        item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsUserCheckable)
        self.tree.blockSignals(False)
        self._count()

    def _count(self) -> None:
        count = len(self.accepted_indexes())
        self.apply_button.setEnabled(count > 0)
        if self.mode == "keep":
            self.apply_button.setText(f"Keep {count} Ticked (5 Apply puts them in)" if count else "Keep Ticked")
        elif self.mode == "after":
            self.apply_button.setText(f"{count} applied")
        else:
            self.apply_button.setText(f"Apply {count}" if count else "Apply")

    def _revise(self) -> None:
        text = self.revision_request()
        if text:
            self.revise_button.setEnabled(False)
            self.reviseRequested.emit(text)

    def revision_done(self) -> None:
        self.revise_button.setEnabled(True)
        self.revision.clear()


# Where a paid provider's API key comes from (owner's question 10, 12 November 2026): a chat subscription does not
# include API use, so a key that is not accepted is explained, never guessed around.
KEY_HELP = {
    "claude": ("An Anthropic API key comes from console.anthropic.com and uses API credits bought there; a Claude.ai "
               "subscription (Pro or Max) does not include API use."),
    "openai": ("An OpenAI API key comes from platform.openai.com and needs API billing there; ChatGPT Plus does not "
               "include API use."),
    "gemini": "A Gemini API key comes from Google AI Studio (aistudio.google.com).",
}
# Owner's X10: a minimal request, only when pressed; the key never shown (ai_providers.check_key).
KEY_TEST_TIP = ("Checks the key with the provider, only when you press it: it lists the models (free) and sends one "
                "tiny test request (one short line; it costs less than a tenth of a US cent on the usual models), "
                "so a key without credit is found too. The key is never shown or written to a log.")
CONNECTION_TEST_TIP = "Asks the server at the address for its models (nothing leaves this PC for a local server)."
LOCAL_TEST_TIP = "Says which local model is installed; its server starts by itself when Auto Edit plans."
CLI_TEST_TIP = "Checks that Claude Code is installed and signed in with your subscription; no request is sent."


class ModelSettingsDialog(QDialog):
    """Which model plans the edits, and which one (optional) looks at frames. testRequested(provider id, endpoint,
    model, key) asks the window to run Test API Key / Test Connection on a worker (ai_providers.check_key); the
    answer comes back to show_test."""
    testRequested = Signal(str, str, str, str)

    def __init__(self, settings, parent=None, *, video: dict | None = None):
        super().__init__(parent)
        self.settings = settings
        self.video = video  # {"ledger": ai_budget.VideoLedger, "project_id", "name"}: the open video's mode
        self.setWindowTitle("Auto Edit - Model Settings")
        self.setMinimumWidth(560)
        layout = QVBoxLayout(self)
        intro = QLabel("Auto Edit plans with a language model. Offline models run on this PC; paid services need "
                       "your own key (Claude (CLI) uses your Claude subscription instead) and are asked about once "
                       "before anything leaves the PC.")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        form = QFormLayout()
        self.provider = QComboBox()
        chosen = settings.choice("plan")["provider"] if settings is not None and settings.chosen("plan") else ""
        for info in PROVIDERS.values():
            # A plan needs a model ("no model" is the vision task's); Cutroom's own llama.cpp model is hidden (the
            # owner, 17 Nov 2026) unless it is the one chosen now.
            if info.id != NO_MODEL and (info.id != "local" or chosen == "local"):
                self.provider.addItem(info.title, info.id)
        self.provider.setAccessibleName("Model provider")
        form.addRow("Provider", self.provider)
        self.endpoint = QLineEdit()
        self.endpoint.setAccessibleName("Address")
        form.addRow("Address", self.endpoint)
        model_row = QHBoxLayout()
        self.model = QComboBox()
        self.model.setEditable(True)
        self.model.setAccessibleName("Model")
        self.test_button = QPushButton("Test API Key")
        self.test_button.clicked.connect(self._test)
        model_row.addWidget(self.model, 1)
        model_row.addWidget(self.test_button)
        form.addRow("Model", model_row)
        self.key = QLineEdit()
        self.key.setEchoMode(QLineEdit.EchoMode.Password)
        self.key.setAccessibleName("API key")
        self.key.setPlaceholderText("Only for paid services; stored encrypted for your Windows account")
        form.addRow("API key", self.key)
        layout.addLayout(form)
        self.note = QLabel()
        self.note.setWordWrap(True)
        self.note.setProperty("role", "caption")
        layout.addWidget(self.note)
        self.status = QLabel()
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self._build_vision(layout)
        self._build_advanced(layout)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        choice = settings.choice("plan")
        self.provider.setCurrentIndex(max(0, self.provider.findData(choice["provider"])))
        self.provider.currentIndexChanged.connect(self._provider_changed)
        self._provider_changed(keep=choice)
        self._vision_load(choice)
        self.provider.currentIndexChanged.connect(self._vision_changed)

    # ----------------------------------------------------------------------------- advanced: Local / Paid / Mixed
    def _build_advanced(self, layout) -> None:
        """Advanced: the open video's mode and budget, what it spent, and "Use this every time" (owner's X7)."""
        box = QGroupBox("Advanced: Local, Paid or Mixed AI")
        form = QFormLayout(box)
        default = self.settings.mode_default()
        record = None
        if self.video is not None:
            record = self.video["ledger"].read(self.video["project_id"])
        self.mode = QComboBox()
        self.mode.setAccessibleName("AI for this video")
        for key in MODES:
            self.mode.addItem(MODE_WORDS[key], key)
        mode = (record or {}).get("mode") or (default or {}).get("mode") or "local"
        self.mode.setCurrentIndex(max(0, self.mode.findData(mode)))
        form.addRow("This video", self.mode)
        budget = (record or {}).get("budget_usd") if record and record.get("mode") else None
        self.budget = _budget_box(budget if budget is not None else (default or {}).get("budget_usd",
                                                                                      DEFAULT_BUDGET_USD))
        form.addRow("Budget for this video", self.budget)
        if self.video is not None:
            spent = QLabel(self.video["ledger"].summary(self.video["project_id"]))
        else:
            spent = QLabel("Open a project to see what its video spent.")
        spent.setWordWrap(True)
        self.spent = spent
        form.addRow("Spent", spent)
        self.every_time = QCheckBox("Use this every time (new videos are not asked)")
        self.every_time.setChecked(default is not None)
        form.addRow("", self.every_time)
        # The video's title and caption languages (R14), asked with the mode; changed here later.
        if self.video is not None:
            languages = self.video["ledger"].languages(self.video["project_id"], self.video.get("spoken"))
        else:
            languages = default_languages()
        self.title_languages = LanguageRow("Titles", languages["title"])
        self.caption_languages = LanguageRow("Captions", languages["caption"])
        form.addRow("Title languages", self.title_languages)
        form.addRow("Caption languages", self.caption_languages)
        self.title_languages.setEnabled(self.video is not None)
        self.caption_languages.setEnabled(self.video is not None)
        self._languages_start = self.advanced_languages()
        paid = self.settings.paid_choice()
        self.mode_note = QLabel("Paid and Mixed use " + (f"{PROVIDERS[paid['provider']].title}." if paid else
                                "a paid provider with your key; none is connected yet, so videos use Local."))
        self.mode_note.setWordWrap(True)
        self.mode_note.setProperty("role", "caption")
        form.addRow("", self.mode_note)
        self.mode.setEnabled(self.video is not None)
        self.budget.setEnabled(self.video is not None)
        self._advanced_start = self.advanced_values()
        layout.addWidget(box)

    def advanced_values(self) -> tuple[str, float, bool]:
        """(this video's mode, its budget in dollars, use every time) as the Advanced part shows them."""
        return self.mode.currentData(), round(self.budget.value(), 2), self.every_time.isChecked()

    def advanced_languages(self) -> dict:
        """{"title": [codes], "caption": [codes]}: this video's title and caption languages as shown (R14)."""
        return {"title": self.title_languages.codes(), "caption": self.caption_languages.codes()}

    def _save_advanced(self) -> None:
        mode, budget, every = self.advanced_values()
        changed = (mode, budget, every) != self._advanced_start
        if self.video is not None:
            ledger, project_id = self.video["ledger"], self.video["project_id"]
            languages = self.advanced_languages()
            record = ledger.read(project_id)
            # Languages the owner changed are kept; ones never chosen keep following the spoken language.
            if languages != self._languages_start or (record["title_languages"] and record["caption_languages"]):
                ledger.set_languages(project_id, languages["title"], languages["caption"])
            # A video that was not asked yet keeps waiting for the question unless the owner changed something.
            if record["mode"] or changed:
                ledger.set_mode(project_id, mode, budget, name=self.video.get("name", ""))
        if every:
            self.settings.set_mode_default(mode, budget)
        elif self._advanced_start[2]:
            self.settings.set_mode_default(None)

    # ----------------------------------------------------------------------------- vision (optional)
    def _build_vision(self, layout) -> None:
        import ai_local
        use = QLabel(VISION_USE)
        use.setWordWrap(True)
        layout.addWidget(use)
        form = QFormLayout()
        self.vision = QComboBox()
        self.vision.setAccessibleName("Vision model")
        default = self.settings.vision_default()
        self._vision_why = default["why"]
        self.vision.addItem(f"Default for this PC: {self._describe(default)}", "default")
        self.vision.addItem("No vision model: the face and scene detectors on this PC do the work", NO_MODEL)
        for key in VISION_MODELS:
            self.vision.addItem(f"On this PC: {ai_local.MODELS[key]['title']} - installed with Set Up Local AI",
                                f"local:{key}")
        self.vision.addItem("The provider above, with the vision model below (a paid service, or a model that "
                            "sees in Ollama or LM Studio)", "plan")
        form.addRow("Vision", self.vision)
        self.vision_model = QLineEdit()
        self.vision_model.setAccessibleName("Vision model name")
        self.vision_model.setPlaceholderText("Empty: the model above. Or one of the same provider that sees, for "
                                             "example qwen2.5vl:3b")
        form.addRow("Vision model", self.vision_model)
        layout.addLayout(form)
        self.vision_note = QLabel()
        self.vision_note.setWordWrap(True)
        self.vision_note.setProperty("role", "caption")
        layout.addWidget(self.vision_note)
        self.vision.currentIndexChanged.connect(self._vision_changed)
        self.vision_model.textChanged.connect(self._vision_changed)

    @staticmethod
    def _describe(choice: dict) -> str:
        """A vision choice in words."""
        import ai_local
        if choice["provider"] == NO_MODEL:
            return "no vision model"
        if choice["provider"] == "local":
            return ai_local.MODELS.get(choice["model"], {}).get("title", "Cutroom's local model")
        return f"{PROVIDERS[choice['provider']].title}, {choice['model'] or 'its default model'}"

    def _vision_load(self, plan: dict) -> None:
        """Select the stored vision choice (the default when none is stored)."""
        self._vision_kept = None
        data, model = "default", ""
        if self.settings.chosen("vision"):
            choice = self.settings.choice("vision")
            if choice["provider"] == NO_MODEL:
                data = NO_MODEL
            elif choice["provider"] == "local" and choice["model"] in VISION_MODELS:
                data = f"local:{choice['model']}"
            elif choice["provider"] == plan["provider"]:
                data, model = "plan", "" if choice["model"] == plan["model"] else choice["model"]
            else:  # Another provider than the one above: kept as it is unless the owner picks something else.
                self._vision_kept = choice
                self.vision.addItem(f"As chosen before: {self._describe(choice)}", "kept")
                data = "kept"
        self.vision_model.setText(model)
        self.vision.setCurrentIndex(max(0, self.vision.findData(data)))
        self._vision_changed()

    def _vision_changed(self, _index=None) -> None:
        data = self.vision.currentData()
        self.vision_model.setEnabled(data == "plan")
        note = VISION_USE.split(". ", 1)[0] + "."  # "Optional."
        sends = None
        if data == "default":
            note = self._vision_why
            default = self.settings.vision_default()
            sends = default["provider"]
        elif data == "plan":
            sends = self.provider.currentData()
            model = self.vision_model.text().strip() or self.model.currentText().strip()
            if sends == "local":
                note += " Cutroom's local model sees pictures only when Qwen3-VL is installed (Set Up Local AI)."
            elif sends == "claude_cli":
                note += (" Claude (CLI) reads text only, so it is never sent frames: choose a vision model on this "
                         "PC.")
            elif sends not in ("claude", "gemini", "openai") and not model_can_see(model):
                note += (f" '{model or '(none)'}' is not the name of a model that sees pictures, so Cutroom will not "
                         "send it frames: type one that does as the vision model.")
        elif data == "kept" and self._vision_kept:
            sends = self._vision_kept["provider"]
        elif isinstance(data, str) and data.startswith("local:"):
            note = self._local_vision_note(data.split(":", 1)[1])
        elif data == NO_MODEL:
            note = "Nothing is asked of a model; the detectors on this PC do the work."
        if sends in PROVIDERS and PROVIDERS[sends].leaves_pc:
            note += f" {WHAT_LEAVES_FRAMES} You are asked once before the first frame leaves."
        self.vision_note.setText(note)

    @staticmethod
    def _local_vision_note(key: str) -> str:
        """A vision model on this PC: what it is meant for (its own memory figure: 12 GB for the 2B, 16 GB for the
        4B) and, when this PC is below that, the warning in plain words (owner's S04 / 24; ai_local.fit on the PC
        check the vision default already read)."""
        import ai_local
        from ai_providers import _pc_check
        need = ai_local.model_need(key)
        note = (f"Runs on this PC; nothing leaves it. {ai_local.MODELS[key]['title']} is meant for PCs with "
                f"{need['pc_gb']} GB of memory and a graphics card.")
        warning = ai_local.fit(key, _pc_check())["warning"]
        return f"{note} Warning: {warning}" if warning else note

    def vision_values(self) -> tuple[str, str, str] | None:
        """(provider, model, endpoint) the vision choice saves; None: follow the default for this PC."""
        data = self.vision.currentData()
        if data == "default":
            return None
        if data == NO_MODEL:
            return NO_MODEL, "", ""
        if data == "kept" and self._vision_kept:
            return self._vision_kept["provider"], self._vision_kept["model"], self._vision_kept["endpoint"]
        if isinstance(data, str) and data.startswith("local:"):
            return "local", data.split(":", 1)[1], ""
        provider, endpoint, model, _key = self.values()
        return provider, self.vision_model.text().strip() or model, endpoint

    def _save_vision(self) -> None:
        values = self.vision_values()
        if values is None:
            self.settings.reset("vision")
            return
        provider, model, endpoint = values
        info = PROVIDERS[provider]
        self.settings.choose("vision", provider, model, "" if endpoint == info.endpoint else endpoint)

    def _provider_changed(self, _index=None, *, keep=None) -> None:
        info = PROVIDERS[self.provider.currentData()]
        self.endpoint.setText((keep or {}).get("endpoint") or info.endpoint)
        self.endpoint.setEnabled(info.id not in ("claude", "gemini"))
        self.model.clear()
        model = (keep or {}).get("model") or info.model
        if info.id == "local" and not model:  # Cutroom's own server runs the model Set Up Local AI installed.
            model = (local_install() or {}).get("model_key", "")
        self.model.setEditText(model)
        self.key.setEnabled(info.needs_key or info.id == "openai_compatible")
        self.key.setText(self.settings.key(info.id))
        self.test_button.setText("Test API Key" if info.needs_key else "Test Connection")
        self.test_button.setToolTip(KEY_TEST_TIP if info.needs_key else LOCAL_TEST_TIP if info.id == "local"
                                    else CLI_TEST_TIP if info.id == "claude_cli" else CONNECTION_TEST_TIP)
        self.endpoint.setPlaceholderText("Empty: Cutroom finds Claude Code by itself; or the path of claude.exe"
                                         if info.id == "claude_cli" else "")
        self.note.setText(info.note + (f" {WHAT_LEAVES}" if info.leaves_pc else ""))
        self.status.clear()

    @staticmethod
    def local_status() -> str:
        """What Cutroom's own local model is, in words: it is not running until a plan needs it, so asking its
        address while the dialog is open could only say "could not reach" (the owner's screenshot, 13 November)."""
        import ai_local
        record = local_install()
        if record is None:
            return ("No local model is installed yet. Auto Edit > Set Up Local AI checks this PC and installs one; "
                    "afterwards Auto Edit plans offline.")
        title = ai_local.MODELS.get(record.get("model_key"), {}).get("title", Path(record.get("model", "")).name)
        return (f"Installed: {title}. It is not running now: Cutroom starts it by itself when Auto Edit plans (the "
                "first plan waits while it loads, up to a few minutes) and stops it when Cutroom closes.")

    def values(self) -> tuple[str, str, str, str]:
        return (self.provider.currentData(), self.endpoint.text().strip(), self.model.currentText().strip(),
                self.key.text().strip())

    def _test(self) -> None:
        provider, _endpoint, _model, key = self.values()
        info = PROVIDERS[provider]
        if provider == "local":
            self.status.setText(f"{info.title}: {self.local_status()}")
            return
        if info.needs_key and not key:
            self.status.setText(f"{info.title}: enter the API key first, then press Test API Key. "
                                + KEY_HELP.get(provider, ""))
            return
        self.status.setText(f"Testing {info.title}...")
        self.test_button.setEnabled(False)
        self.testRequested.emit(*self.values())

    def show_models(self, models: list, error: str = "") -> None:
        """The test's answer: which provider, whether the key (or address) works, and - for a key that was not
        accepted - where a key comes from (a chat subscription is not API access)."""
        self.test_button.setEnabled(True)
        info = PROVIDERS[self.provider.currentData()]
        if error:
            help_text = KEY_HELP.get(info.id, "") if info.needs_key else ""
            self.status.setText(f"{info.title}: {error}" + (f" {help_text}" if help_text else ""))
            return
        current = self.model.currentText()
        self.model.clear()
        self.model.addItems(models)
        self.model.setEditText(current if current in models or not models else models[0])
        if info.needs_key:
            self.status.setText(f"{info.title}: the key works ({len(models)} model(s) listed). A working key can "
                                "still have no credits; the first plan then says so.")
        else:
            self.status.setText(f"{info.title}: connected, {len(models)} model(s)." if models
                                else f"{info.title}: connected, but no model is loaded.")

    def show_test(self, check) -> None:
        """Test API Key's answer (ai_providers.KeyCheck): its sentence - the provider named, the key never shown -
        and the models it listed in the Model box (the model typed stays)."""
        self.test_button.setEnabled(True)
        self.status.setText(check.message)
        if check.models:
            current = self.model.currentText().strip()
            self.model.clear()
            self.model.addItems(list(check.models))
            self.model.setEditText(current or check.models[0])

    def _save(self) -> None:
        provider, endpoint, model, key = self.values()
        if not model and provider != "local":  # Cutroom's own server answers with the model it was started with.
            self.status.setText("Choose or type a model.")
            return
        info = PROVIDERS[provider]
        self.settings.choose("plan", provider, model, "" if endpoint == info.endpoint else endpoint)
        if self.key.isEnabled():
            self.settings.set_key(provider, key)
        self._save_vision()
        self._save_advanced()
        self.accept()


__all__ = ["LanguageRow", "ModelSettingsDialog", "OverBudgetDialog", "PlanReviewDialog", "VISION_MODELS",
           "VideoModeDialog", "ask_over_budget", "ask_video_mode", "consent_dialog", "describe_args"]
