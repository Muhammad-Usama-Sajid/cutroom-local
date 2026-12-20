"""Auto Edit panel (owner, 2026-11-06: "Auto Edit is basic - make it extra high-end, in its own separate
panel, with every necessary option"; plan v2 B7 "Learn and Auto Edit panels clearer", 13 November 2026).

The panel of the Auto Edit workspace, grouped by the job in folding groups (ui_kit.CollapsibleGroup, each
remembering whether it was open): "Plan with AI" (the goal, Complete Edit, the numbered steps), "Clean a talk",
"Make" (Find Shorts, Assemble from Script, Daily Short), "Captions", "Shorts", "Sound" and "Settings and setup".
Every button runs the same command as its menu entry and says what it does in the words of ui_command_catalog (one
source of words). A group whose tools work on the selected clip shows an EmptyState while no clip is selected.
The offline-AI planner (PC check and one-click model install, analysis, proposals with reasons, review and apply to
the open sequence) is built on this panel.
"""

from __future__ import annotations

from PySide6.QtCore import QSignalBlocker, Signal
from PySide6.QtWidgets import QCheckBox, QComboBox, QHBoxLayout, QPushButton, QScrollArea, QVBoxLayout, QWidget

import ui_kit
from ui_command_catalog import UI_COMMANDS

TEAM_TIP = ("Plan with a team: a Director chooses the members the goal needs (Editor, Captions, Graphics, Audio), "
            "each plans its own part, and Cutroom merges and checks the result. A team sends several requests: with "
            "a model on a laptop it takes several times as long as one planner.")
NO_CLIP = "No clip is selected. These tools work on the selected clip: click a clip on the timeline first."

# The tool groups, by the job: (group key, title, caption, [(action key, button text, catalog id, needs a clip)]).
# An action key in WINDOW_ACTIONS is sent to the window as actionRequested(key) (the window runs the menu command);
# the others have their own signal or call the window's method (WINDOW_CALLS).
GROUPS = (
    ("clean", "Clean a talk", "Remove what slows a talk down. Each tool shows its proposals first; one undo brings "
     "back what you removed.", (
        ("pauses", "Find Pauses…", "find_pauses_in_selected_clip", True),
        ("speech_cleanup", "Clean Up Speech…", "clean_up_speech_fillers_repeats_noise", True),
        ("transcript_cut", "Cut by Transcript…", "cut_by_transcript", True),
        ("rules", "Clean with Rules", "clean_a_talk_with_rules_no_model", False),
    )),
    ("make", "Make", "New videos from this one: the main edit stays as it is.", (
        ("find_shorts", "Find Shorts…", "find_shorts", False),
        ("assemble_from_script", "Assemble from Script…", "assemble_from_script", False),
        ("daily_short", "Daily Short", "complete_edit", False),
    )),
    ("captions", "Captions", "Speech to text runs on this PC (Urdu, Hindi, English and more).", (
        ("auto_captions", "Auto Captions…", "auto_captions_transcribe_word_highlighted_captions", True),
        ("transcribe", "Transcribe Offline…", "transcribe_media_offline_whisper", False),
        ("captions_from_transcript", "Captions from Transcript", "create_editable_captions_from_transcript", False),
    )),
    ("shorts", "Shorts", "From a landscape talk to a vertical Short.", (
        ("reframe", "Reframe for Vertical…", "reframe_for_vertical_shorts_fill_the_frame_follow_the_subject", False),
        ("isolate", "Isolate Subject…", "isolate_subject_blur_remove_background", True),
    )),
    ("sound", "Sound", "Levels and clarity for the whole sequence.", (
        ("loudness", "Normalize Loudness…", "normalize_loudness", False),
        ("ducking", "Audio Ducking…", "audio_ducking", False),
        ("audio_cleanup", "Audio Cleanup…", "audio_cleanup", True),
    )),
    ("setup", "Settings and setup", "Which model plans, folders that are planned by themselves, and what Vidu "
     "learned.", (
        ("settings", "Model Settings…", "auto_edit_model_settings", False),
        ("local", "Set Up Local AI…", "set_up_local_ai", False),
        ("watch", "Watch Folders…", "watch_folders", False),
        ("resume", "Resume Complete Edit…", "resume_complete_edit", False),
        ("queue", "Review Queue", "review_queue", False),
        ("learned", "{agent} Panel...", "panel_vidu", False),
    )),
)
WINDOW_ACTIONS = frozenset({"pauses", "speech_cleanup", "transcript_cut", "auto_captions", "transcribe",
                            "captions_from_transcript", "reframe", "isolate", "loudness", "ducking", "audio_cleanup"})
# Buttons that call a method of the window (or of its Auto Edit controller) found through the parent chain, the
# way showEvent finds the controller: the window needs no new connection for them.
WINDOW_CALLS = {"find_shorts": "find_shorts", "assemble_from_script": "assemble_from_script",
                "resume": "auto_edit.resume_complete_edit"}
CATALOG_IDS = {key: command_id for _group, _title, _caption, actions in GROUPS
               for key, _text, command_id, _clip in actions}
CATALOG_IDS["complete"] = "complete_edit"


def catalog_tip(command_id: str) -> str:
    """A button's tooltip from the menu command's catalog entry: what it does, then when to use it."""
    description, use_when = UI_COMMANDS[command_id]
    return f"{description}\nUse it when: {use_when}"


class AutoEditPanel(QWidget):
    actionRequested = Signal(str)
    planRequested = Signal(str)        # Order of work step 9: plan, review and apply a goal (auto_plan.GOALS key)
    stepRequested = Signal(str, str)   # Step 10: one of Vidu's steps (analyze / plan / check / review / apply), goal
    completeRequested = Signal(str)    # Step 10 (owner's request 73): Complete Edit for a goal
    rulesRequested = Signal()          # Clean a talk without a model (the pauses)
    modelSettingsRequested = Signal()
    localSetupRequested = Signal()     # Step 9 part 2: Cutroom's own local model
    watchRequested = Signal()
    queueRequested = Signal()
    learnedRequested = Signal()        # Step 10: the Vidu panel (Inbox, Rules, Memory, Improving, Why)
    teamChanged = Signal(bool)         # Step 15: the owner turned the Team switch on (a team plans) or off

    def __init__(self, parent=None, *, memory: ui_kit.PanelMemory | None = None):
        super().__init__(parent)
        self._team_attached = False
        self._selection_attached = False
        self.memory = memory if memory is not None else ui_kit.panel_memory()
        self.groups: dict[str, ui_kit.CollapsibleGroup] = {}
        self.empty_states: dict[str, ui_kit.EmptyState] = {}
        self.clip_buttons: list[QPushButton] = []
        self.buttons: dict[str, QPushButton] = {}
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        outer.addWidget(self.scroll)
        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setContentsMargins(ui_kit.SPACE[1], ui_kit.SPACE[1], ui_kit.SPACE[1], ui_kit.SPACE[1])
        layout.setSpacing(ui_kit.SPACE[1])
        self.intro = ui_kit.caption("Automatic editing, grouped by the job. Undo always brings an edit back.")
        layout.addWidget(self.intro)
        layout.addWidget(self._plan_group())
        for key, title, caption, actions in GROUPS:
            layout.addWidget(self._tool_group(key, title, caption, actions))
        layout.addStretch(1)
        self.scroll.setWidget(body)

    def inside_vidu(self) -> None:
        """Shown as the Vidu panel's Tools tab: the "Plan with AI" box (a goal, Complete Edit, the numbered steps)
        goes - Vidu's chat above starts and changes an edit; the tools stay."""
        self.groups["plan"].setVisible(False)
        self.intro.setText("Tools for one job at a time. To edit the whole video, tell Vidu in the chat above.")
        for key in ("local",):  # Cutroom's own llama.cpp model is hidden (the owner, 17 Nov 2026).
            button = self.buttons.get(key) or self.plan_buttons.get(key)
            if button is not None:
                button.setVisible(False)

    def _group(self, key: str, title: str, caption: str) -> ui_kit.CollapsibleGroup:
        group = ui_kit.CollapsibleGroup(title, caption, key=f"auto_edit.{key}", memory=self.memory)
        self.groups[key] = group
        return group

    def _tool_group(self, key: str, title: str, caption: str, actions) -> ui_kit.CollapsibleGroup:
        group = self._group(key, title, caption)
        if any(clip for _key, _text, _command, clip in actions):
            empty = ui_kit.EmptyState(NO_CLIP)
            empty.layout().setContentsMargins(0, 0, 0, 0)
            empty.setVisible(False)
            self.empty_states[key] = group.add(empty)
        from flow_layout import FlowLayout
        from vidu import AGENT_NAME
        row_host = QWidget()
        flow = FlowLayout(row_host, spacing=ui_kit.SPACE[1], line_spacing=ui_kit.SPACE[0])  # Wraps; never overlaps.
        for action, text, command_id, clip in actions:
            text = text.format(agent=AGENT_NAME)
            button = QPushButton(text)
            button.setToolTip(catalog_tip(command_id))
            button.setAccessibleName(text.rstrip("…"))
            button.clicked.connect(lambda _checked=False, action=action: self._run(action))
            flow.addWidget(button)
            if clip:
                self.clip_buttons.append(button)
            if action in WINDOW_ACTIONS:
                self.buttons[action] = button
            else:
                self.plan_buttons[action] = button
        group.add(row_host)
        return group

    def _plan_group(self) -> ui_kit.CollapsibleGroup:
        """Vidu (steps 9-10): a goal; Complete Edit runs every step in one go, or the steps one by one (analyze,
        plan, check, review, apply) - a plan of Cutroom commands, checked on a copy, applied to the open sequence
        after a recovery checkpoint (a Daily Short: a new vertical sequence)."""
        from auto_plan import GOALS
        from flow_layout import FlowLayout
        from vidu import AGENT_NAME, text
        group = self._group("plan", "Plan with AI",
                            f"Choose a goal. {AGENT_NAME} plans the edit as Cutroom commands with your rules and "
                            "memory, checks every step on a copy and fixes what it finds. The changes go onto this "
                            "sequence as one undo step after a recovery checkpoint; a Daily Short becomes a new "
                            "vertical sequence.")
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        self.goal = QComboBox()
        for key, (title, _task, _tags) in GOALS.items():
            self.goal.addItem(title, key)
        self.goal.setAccessibleName("Auto Edit goal")
        self.goal.setToolTip("The goal Complete Edit and the numbered steps work towards.")
        row.addWidget(self.goal, 1)
        self.team = QCheckBox("Team")
        self.team.setToolTip(TEAM_TIP)
        self.team.setAccessibleName("Plan with a team")
        self.team.toggled.connect(self.teamChanged.emit)
        row.addWidget(self.team)
        group.add_layout(row)
        self.complete_button = QPushButton(text("complete_edit"))
        self.complete_button.setToolTip(catalog_tip("complete_edit"))
        self.complete_button.setAccessibleName(text("complete_edit"))
        self.complete_button.setProperty("primary", True)  # ui_theme styles QPushButton[primary="true"]
        self.complete_button.clicked.connect(lambda: self.completeRequested.emit(self.goal.currentData()))
        group.add(self.complete_button)
        steps = QWidget()
        flow = FlowLayout(steps)
        flow.setContentsMargins(0, 0, 0, 0)
        self.step_buttons: dict[str, QPushButton] = {}
        for key in ("analyze", "plan", "check", "review", "apply"):
            button = QPushButton(text(f"step_{key}"))
            button.setToolTip(text(f"step_{key}_tip"))
            button.setAccessibleName(text(f"step_{key}"))
            button.clicked.connect(lambda _checked=False, key=key: self.stepRequested.emit(key, self.goal.currentData()))
            flow.addWidget(button)
            self.step_buttons[key] = button
        group.add(steps)
        # Local / Paid / Mixed (owner's decision X7): this video's mode and what it spent, kept up to date by the
        # window's Auto Edit controller (show_video_mode).
        self.video_mode = ui_kit.caption("AI for this video: chosen at the first plan.")
        self.video_mode.setToolTip("Local, Paid or Mixed AI and the budget of this video: Model Settings... > "
                                   "Advanced changes them.")
        group.add(self.video_mode)
        self.plan_buttons: dict[str, QPushButton] = {
            "complete": self.complete_button,
            **{f"step_{key}": button for key, button in self.step_buttons.items()}}
        return group

    @property
    def queue_button(self) -> QPushButton:
        return self.plan_buttons["queue"]

    # ----- running a button
    def _run(self, action: str) -> None:
        if action in WINDOW_ACTIONS:
            self.actionRequested.emit(action)
        elif action == "daily_short":
            index = self.goal.findData("daily_short")
            if index >= 0:
                self.goal.setCurrentIndex(index)
            self.completeRequested.emit("daily_short")
        elif action in WINDOW_CALLS:
            self._call_window(WINDOW_CALLS[action])
        else:
            signals = {"rules": self.rulesRequested, "settings": self.modelSettingsRequested,
                       "local": self.localSetupRequested, "watch": self.watchRequested,
                       "queue": self.queueRequested, "learned": self.learnedRequested}
            signals[action].emit()

    def _window(self, attribute: str):
        """The first widget up the parent chain that has ``attribute`` (the main window or a stand-in), or None."""
        widget = self.parent()
        while widget is not None:
            if getattr(widget, attribute, None) is not None:
                return widget
            widget = widget.parent()
        return None

    def _call_window(self, path: str) -> bool:
        """Call the window's method named by ``path`` ("find_shorts", "auto_edit.resume_complete_edit")."""
        first, _dot, rest = path.partition(".")
        owner = self._window(first)
        if owner is None:
            return False
        target = getattr(owner, first)
        if rest:
            target = getattr(target, rest, None)
        if not callable(target):
            return False
        target()
        return True

    # ----- the selected clip
    def set_clip_selected(self, selected: bool) -> None:
        """Show the groups' EmptyState while no clip is selected (the clip tools' dialogs still say what they need)."""
        for empty in self.empty_states.values():
            empty.setVisible(not selected)

    def _attach_selection(self) -> None:
        owner = self._window("timeline")
        timeline = getattr(owner, "timeline", None)
        signal = getattr(timeline, "selectionChanged", None)
        if signal is None or not hasattr(signal, "connect"):
            return
        self._selection_attached = True
        signal.connect(lambda clip_id: self.set_clip_selected(bool(clip_id)))
        self.set_clip_selected(bool(getattr(timeline, "selected_clip_id", "")))

    def set_team(self, on: bool, why: str = "") -> None:
        """Show the Team switch's state (and why it is so in its tooltip) without reporting it as the owner's
        change."""
        with QSignalBlocker(self.team):
            self.team.setChecked(bool(on))
        self.team.setToolTip(TEAM_TIP + (f"\n{why}" if why else ""))

    def showEvent(self, event) -> None:
        """The first time the panel shows, its window's Auto Edit controller gives the Team switch its state and
        hears the owner's changes (AutoEditController.attach_team_switch); the timeline's selection is watched for
        the EmptyStates; the shared panel memory is attached to the window's data folder."""
        super().showEvent(event)
        if not self._selection_attached:
            self._attach_selection()
        owner = self._window("data_dir")
        if owner is not None and self.memory.path is None:
            from pathlib import Path
            self.memory.attach(Path(owner.data_dir) / "panels.json")
        if self._team_attached:
            return
        widget = self.parent()
        while widget is not None:
            controller = getattr(widget, "auto_edit", None)
            if callable(getattr(controller, "attach_team_switch", None)):
                self._team_attached = True
                controller.attach_team_switch(self)
                return
            widget = widget.parent()

    def set_inbox_count(self, count: int) -> None:
        from vidu import AGENT_NAME
        self.plan_buttons["learned"].setText(f"{AGENT_NAME} Panel ({count})..." if count else f"{AGENT_NAME} Panel...")

    def set_video_mode(self, words: str) -> None:
        """This video's AI mode and spending in words (AutoEditController.video_mode_words)."""
        self.video_mode.setText(words)

    def set_queue_count(self, count: int) -> None:
        self.queue_button.setText(f"Review Queue ({count})" if count else "Review Queue")


__all__ = ["AutoEditPanel", "CATALOG_IDS", "GROUPS", "NO_CLIP", "WINDOW_ACTIONS", "WINDOW_CALLS", "catalog_tip"]
