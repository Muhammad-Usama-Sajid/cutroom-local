"""Learn panel (owner, 2026-11-06: "Learn must be its own separate panel with all necessary features").

The panel of the Learn workspace: every style profile in one list, what each one measured (cut rhythm,
shot lengths and their spread, tool usage, per-video consistency), a chart of its shot lengths, its versions
(switch the active one), its notes and rules, and the actions: learn from a reference video, from the open
timeline or from a folder of one creator's videos, compare the open timeline with a style, open the decision
log. The measuring and storage live in style_profiles.py; the window runs the long jobs.

12 November decisions: Learn from Many Videos (ReferencesDialog: 10-15 videos, up to 25, pictures, written
instructions - P07 / P09); the notes are marked in the Style DNA where they decide (P08); Save as Style (P10);
Export / Import Style (style_package.py, P11); Fonts and Licences (FontsDialog, font_licences.py, Q19); Read Notes
with AI (follows the video's Local / Paid / Mixed choice, Q18).

13 November (plan v2 B7, section 6.6 "Learn and Auto Edit panels clearer"): the panel is grouped by the job in
folding groups that remember their state - "Learn a style" (video / timeline / folder / many references), "This
style" (what it measured, the chart, the Learn report), "Style DNA" (versions, looks, Save as Style), "Your notes"
and "Share" (export / import a package, fonts). The Learn report (learn_report, plan section 6.4) says in plain
words what to keep, what carries over to other videos and the limits of the evidence. The buttons say what they do
in the words of ui_command_catalog.

13 November (Phase E wave 2 batch N, skill_capture.py): "Share" also has "Save My Last Edit as a Skill..." - the
open project's recent edit becomes a draft skill the owner checks and saves in the review dialog
(skill_capture_dialog.py). The window may connect saveEditAsSkillRequested; while nothing is connected, the panel
opens the dialog itself for the window it sits in.
"""

from __future__ import annotations

from typing import Callable

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout,
                               QHeaderView, QLabel, QLineEdit, QListWidget, QListWidgetItem, QPlainTextEdit,
                               QPushButton, QScrollArea, QSplitter, QTableWidget, QTableWidgetItem, QVBoxLayout,
                               QWidget)

import ui_kit
from flow_layout import FlowLayout
from ui_command_catalog import UI_COMMANDS
from ui_theme import color as theme_color

# Each button's words come from its menu command's catalog entry (one source of words).
CATALOG_IDS = {"references": "learn_style_from_many_references", "video": "learn_style_from_reference_video",
               "timeline": "learn_style_from_this_timeline", "folder": "learn_creator_style_from_folder_of_videos",
               "compare": "compare_timeline_to_style", "log": "style_profiles_and_decision_log",
               "export": "export_style_package", "import": "import_style_package",
               "fonts": "fonts_and_their_licences", "read_notes": "read_style_notes_with_ai",
               "save_notes": "edit_style_notes_and_rules"}
SAVE_SKILL_TIP = ("Write the open project's recent edit as a skill: its steps in plain words, the commands to "
                  "prefer and to avoid, and your recitation rules. You check it and press Save.\nUse it when: you "
                  "made an edit you want Auto Edit to repeat on later videos.")
KINDS = {"reference_video": "a reference video", "timeline": "an edited timeline",
         "creator_library": "a folder of one creator's videos", "references": "many reference videos",
         "taught": "your own description"}
REFERENCE_VIDEOS_TIP = ("Videos edited the way you like (3-15 of the same kind). Each one is measured on this PC: "
                        "the pace, how often text graphics come and how long they stay, where they sit, their "
                        "colours, the captions and the zooms. Your words still win.")
TEACH_TIP = ("Describe a style in your own words (English, Roman Urdu or Urdu). Cutroom breaks it into parts - pace, "
             "captions, graphics, colours, sound - shows what it understood and which tool does each part; you "
             "correct any line and save it as your own style.\nUse it when: you can say how the edit should look, "
             "with or without a reference video.")


def catalog_tip(command_id: str) -> str:
    description, use_when = UI_COMMANDS[command_id]
    return f"{description}\nUse it when: {use_when}"

# Shot-length buckets of the chart, in seconds (the last one is open-ended).
BUCKETS = ((0, 1), (1, 2), (2, 3), (3, 5), (5, 8), (8, 13), (13, None))


def bucket_counts(lengths_ms) -> list[int]:
    counts = [0] * len(BUCKETS)
    for length in lengths_ms:
        seconds = length / 1000
        for index, (low, high) in enumerate(BUCKETS):
            if seconds >= low and (high is None or seconds < high):
                counts[index] += 1
                break
    return counts


class ShotLengthChart(QWidget):
    """Bars: how many shots fall in each length bucket (<1 s, 1-2 s, ... 13 s+)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.counts = [0] * len(BUCKETS)
        self.setMinimumHeight(110)
        self.setAccessibleName("Shot length chart")

    def set_lengths(self, lengths_ms) -> None:
        self.counts = bucket_counts(lengths_ms or [])
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt API
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = self.rect().adjusted(6, 6, -6, -22)
        painter.fillRect(self.rect(), theme_color("surface.base"))
        peak = max(self.counts) or 1
        width = rect.width() / len(self.counts)
        for index, count in enumerate(self.counts):
            height = rect.height() * count / peak
            bar = QRectF(rect.left() + index * width + 3, rect.bottom() - height, width - 6, height)
            painter.fillRect(bar, theme_color("accent"))
            low, high = BUCKETS[index]
            label = f"{low}-{high}s" if high is not None else f"{low}s+"
            painter.setPen(theme_color("text.muted"))
            painter.drawText(QRectF(rect.left() + index * width, rect.bottom() + 4, width, 16),
                             Qt.AlignmentFlag.AlignCenter, label)
            if count:
                painter.setPen(theme_color("text.primary"))
                painter.drawText(QRectF(bar.left(), bar.top() - 16, bar.width(), 14), Qt.AlignmentFlag.AlignCenter,
                                 str(count))
        painter.end()


def profile_rows(profile: dict) -> list[tuple[str, str]]:
    """Plain label / value rows for one measured profile."""
    shots = profile.get("shots", {})
    rows = [("Learned from", {"reference_video": "a reference video", "timeline": "an edited timeline",
                              "creator_library": "a folder of one creator's videos",
                              "references": "many reference videos",
                              "taught": "your own description"}.get(profile.get("kind"), "?")
             + (f" ({profile.get('source')})" if profile.get("source") else ""))]
    if profile.get("note"):
        rows.append(("Note", profile["note"]))
    if profile.get("duration_ms"):
        rows.append(("Length measured", f"{profile['duration_ms'] / 60000:.1f} min"))
    rows.append(("Cuts per minute", f"{profile.get('cuts_per_minute', 0):.1f}"))
    if shots.get("count"):
        rows += [("Shots", str(shots["count"])),
                 ("Typical shot", f"{shots['median_ms'] / 1000:.1f} s (half the shots are shorter)"),
                 ("Most shots", f"{shots['p10_ms'] / 1000:.1f} - {shots['p90_ms'] / 1000:.1f} s"),
                 ("Rhythm variety", f"{shots.get('spread', 0):.2f} (0 = every shot the same length)")]
    if "videos" in profile:
        rows.append(("Videos", str(profile["videos"])))
    if "consistency" in profile:
        rows.append(("Consistency", f"{profile['consistency']:.2f} (0 = every video cut the same way)"))
    usage = profile.get("usage", {})
    for key, label in (("transitions_per_cut", "Fades per cut"), ("speed_changed_share", "Clips with speed changes"),
                       ("color_effect_share", "Clips with colour work"), ("audio_cleanup_share", "Clips with sound cleanup")):
        if key in usage:
            rows.append((label, f"{usage[key]:.0%}"))
    if usage.get("ducking_tracks"):
        rows.append(("Ducked music tracks", str(usage["ducking_tracks"])))
    if isinstance(profile.get("look"), dict):
        from style_profiles import look_words
        rows.append(("Look of the pictures", look_words(profile["look"], heading=False)))
    return rows


def learn_report(profile: dict, *, versions: int = 1, notes: str = "", failures: int = 0) -> str:
    """The Learn report in plain words (plan v2 section 6.4, "The Learn report"): three lines - what to keep from
    this style, what carries over to other videos, and the limits of the evidence it was learned from."""
    shots = profile.get("shots") or {}
    usage = profile.get("usage") or {}
    keep, carry, limits = [], [], []
    first_note = next((line.strip() for line in str(notes or "").splitlines() if line.strip()), "")
    if first_note:
        keep.append(f"your notes come first ({first_note[:80]})")
        carry.append("your notes carry to every video, before anything that was measured")
    cuts = float(profile.get("cuts_per_minute") or 0)
    if shots.get("count"):
        pace = "fast" if cuts >= 20 else "steady" if cuts >= 8 else "slow"
        typical = float(shots.get("median_ms") or 0) / 1000
        keep.append(f"a {pace} pace: {cuts:.1f} cuts a minute and a typical shot of {typical:.1f} s")
        spread = float(shots.get("spread") or 0)
        keep.append("an even rhythm (most shots about the same length)" if spread < 0.35
                    else "a varied rhythm (short and long shots mixed)" if spread > 0.8 else "a mixed rhythm")
        carry.append("the pace and the shot length carry to any talk of the same kind")
    else:
        limits.append("no shots could be measured, so there is no rhythm to keep")
    tools = []
    if float(usage.get("transitions_per_cut") or 0) >= 0.3:
        tools.append("fades at most cuts")
    if float(usage.get("speed_changed_share") or 0) > 0.1:
        tools.append("speed changes")
    if float(usage.get("color_effect_share") or 0) > 0.3:
        tools.append("colour work on most clips")
    if float(usage.get("audio_cleanup_share") or 0) > 0.3:
        tools.append("sound cleanup")
    if usage.get("ducking_tracks"):
        tools.append("music ducked under the voice")
    if tools:
        keep.append("the tools: " + ", ".join(tools))
        carry.append("the tools carry as they are; Auto Edit can use them on any video")
    elif isinstance(profile.get("usage"), dict):
        keep.append("few effects: the cuts do the work")
    if isinstance(profile.get("look"), dict):
        from style_profiles import look_words
        keep.append("the look of the pictures: " + look_words(profile["look"], heading=False))
        carry.append("the look carries only where your pictures are lit and framed the same way")
    kind = profile.get("kind")
    minutes = float(profile.get("duration_ms") or 0) / 60000
    videos = int(profile.get("videos") or 0)
    if kind == "reference_video":
        limits.append(f"measured from one video of {minutes:.1f} min: one video shows one mood, not a whole style")
    elif kind == "timeline":
        limits.append(f"measured from your own timeline ({minutes:.1f} min): it describes your edit, not a reference")
    elif videos:
        limits.append(f"measured from {videos} video{'s' if videos != 1 else ''} ({minutes:.0f} min in all)")
        if videos < 10:
            limits.append("fewer than 10 videos, so one video's mood can weigh too much")
        if float(profile.get("consistency") or 0) > 0.5:
            limits.append(f"the videos differ a lot from each other (consistency {profile['consistency']:.2f}): "
                          "the numbers are an average")
    if kind in ("creator_library", "references") and not isinstance(profile.get("look"), dict):
        limits.append("no pictures were given, so the look is not part of this style")
    if failures:
        limits.append(f"{failures} file{'s' if failures != 1 else ''} could not be read")
    if versions > 1:
        limits.append(f"this is version {versions} of the style; the earlier versions are kept")
    if not keep:
        keep.append("nothing measurable yet")
    if not carry:
        carry.append("nothing yet: learn from more videos, or write notes")
    if not limits:
        limits.append("none known")
    return "\n".join([f"What to keep: {'; '.join(keep)}.", f"What carries over: {'; '.join(carry)}.",
                      f"The limits of the evidence: {'; '.join(limits)}."])


class LearnPanel(QWidget):
    learnVideoRequested = Signal()
    learnTimelineRequested = Signal()
    learnFolderRequested = Signal()
    learnReferencesRequested = Signal()   # many videos, pictures and written instructions at once (P07)
    compareRequested = Signal(str)
    logRequested = Signal()
    exportRequested = Signal(str)         # the style to write as a .cutroomstyle package (P11)
    importRequested = Signal()
    fontsRequested = Signal()             # every installed font and what its licence allows (Q19)
    readNotesRequested = Signal(str, str)  # (style, notes): an AI turns the notes into settings (Q18)
    saveEditAsSkillRequested = Signal()   # the open project's recent edit as a skill (skill_capture.py)
    statusMessage = Signal(str)

    def __init__(self, store_factory: Callable[[], object], parent=None, *, memory: ui_kit.PanelMemory | None = None):
        super().__init__(parent)
        self._store_factory = store_factory
        self.memory = memory if memory is not None else ui_kit.panel_memory()
        self.groups: dict[str, ui_kit.CollapsibleGroup] = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(ui_kit.SPACE[1], ui_kit.SPACE[1], ui_kit.SPACE[1], ui_kit.SPACE[1])
        layout.setSpacing(ui_kit.SPACE[1])
        self.intro = ui_kit.caption("A style is measured, not guessed: how often it cuts, how long shots last, which "
                                    "tools it uses. Auto Edit can follow a style; Compare says how your timeline "
                                    "differs.")
        layout.addWidget(self.intro)

        # 1. Learn a style
        learn = self._group("learn", "Learn a style", "From one video, your own timeline, a creator's folder, or "
                            "10-15 references with pictures and your instructions.")
        actions = FlowLayout()
        self.references_button = QPushButton("Learn from Many Videos…")
        self.references_button.setProperty("primary", True)
        self.references_button.clicked.connect(self.learnReferencesRequested)
        actions.addWidget(self.references_button)
        self.video_button = QPushButton("Learn from a Video…")
        self.timeline_button = QPushButton("Learn from This Timeline")
        self.folder_button = QPushButton("Learn from a Creator's Folder…")
        self.video_button.clicked.connect(self.learnVideoRequested)
        self.timeline_button.clicked.connect(self.learnTimelineRequested)
        self.folder_button.clicked.connect(self.learnFolderRequested)
        for button in (self.video_button, self.timeline_button, self.folder_button):
            actions.addWidget(button)
        # Teach a Style (style_teacher.py): the owner's own words, broken down and saved as his style.
        self.teach_button = QPushButton("Teach a Style…")
        self.teach_button.setToolTip(TEACH_TIP)
        self.teach_button.setAccessibleName("Teach a Style")
        self.teach_button.clicked.connect(self.teach_style)
        actions.addWidget(self.teach_button)
        learn.add_layout(actions)
        layout.addWidget(learn)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(ui_kit.SPACE[0])
        left_layout.addWidget(ui_kit.section_title("Styles"))
        self.profiles = QListWidget()
        self.profiles.setAccessibleName("Style profiles")
        self.profiles.currentItemChanged.connect(lambda _current, _previous: self._show_selected())
        left_layout.addWidget(self.profiles, 1)
        self.empty_hint = ui_kit.EmptyState("No styles yet. Learn one from the videos you like.",
                                            "Learn from Many Videos…")
        self.empty_hint.layout().setContentsMargins(0, 0, 0, 0)
        self.empty_hint.clicked.connect(self.learnReferencesRequested)
        left_layout.addWidget(self.empty_hint)
        splitter.addWidget(left)

        right_scroll = QScrollArea()
        right_scroll.setWidgetResizable(True)
        right_scroll.setFrameShape(right_scroll.Shape.NoFrame)
        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, ui_kit.SPACE[1], 0)
        right_layout.setSpacing(ui_kit.SPACE[1])
        # 2. This style: what it measured, the chart, the Learn report.
        style = self._group("style", "This style", "")
        self.details_box = QWidget()
        self.details = QFormLayout(self.details_box)
        self.details.setContentsMargins(0, 0, 0, 0)
        self.details.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        style.add(self.details_box)
        style.add(ui_kit.caption("Shot lengths"))
        self.chart = ShotLengthChart()
        style.add(self.chart)
        self.report = ui_kit.hint("")
        self.report.setAccessibleName("Learn report")
        self.report.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        style.add(self.report)
        right_layout.addWidget(style)
        # 3. Style DNA: the versions, the editor (its looks, Save as Style, Use in Auto Edit).
        dna = self._group("dna", "Style DNA", "What Auto Edit aims for when it follows this style; every save is a "
                          "new version and the old ones stay.")
        versions = QHBoxLayout()
        versions.addWidget(ui_kit.caption("Version"))
        self.version_combo = QComboBox()
        self.version_combo.setAccessibleName("Style version")
        self.version_combo.setToolTip("Every learning run is kept as a version; the active one is used everywhere.")
        self.version_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.version_combo.setMinimumContentsLength(12)
        versions.addWidget(self.version_combo, 1)
        self.activate_button = QPushButton("Use This Version")
        self.activate_button.setToolTip("Make the chosen version the active one (written in the decision log).")
        self.activate_button.clicked.connect(self._activate_version)
        versions.addWidget(self.activate_button)
        dna.add_layout(versions)
        from style_dna_panel import StyleDnaEditor
        self.dna_editor = StyleDnaEditor()
        self.dna_editor.saveRequested.connect(self._save_dna)
        self.dna_editor.saveAsStyleRequested.connect(self._save_as_style)
        self.dna_editor.deriveRequested.connect(self._derive_dna)
        self.dna_editor.followChanged.connect(self._follow)
        dna.add(self.dna_editor)
        right_layout.addWidget(dna)
        # 4. Your notes and rules.
        notes = self._group("notes", "Your notes and rules", "Your notes win over what the videos show: Auto Edit "
                            "reads them first.")
        self.notes = QPlainTextEdit()
        self.notes.setAccessibleName("Style notes")
        self.notes.setPlaceholderText("For example: jump cut every sentence; zoom to 110 % on punchlines; captions "
                                      "in yellow, two lines at most.")
        self.notes.setMaximumHeight(110)
        self.notes.textChanged.connect(self._notes_changed)
        notes.add(self.notes)
        note_buttons = FlowLayout()
        self.save_notes_button = QPushButton("Save Notes")
        self.save_notes_button.clicked.connect(self._save_notes)
        self.read_notes_button = QPushButton("Read Notes with AI")
        self.read_notes_button.clicked.connect(
            lambda: self.readNotesRequested.emit(self.selected() or "", self.notes.toPlainText()))
        note_buttons.addWidget(self.save_notes_button)
        note_buttons.addWidget(self.read_notes_button)
        notes.add_layout(note_buttons)
        right_layout.addWidget(notes)
        # 5. Share: a style as one package, and the fonts it may carry.
        share = self._group("share", "Share", "A .cutroomstyle file carries the measurements, the Style DNA, the "
                            "notes and the fonts whose licence allows sharing; never the videos.")
        share_buttons = FlowLayout()
        self.export_button = QPushButton("Export Style…")
        self.export_button.clicked.connect(lambda: self.exportRequested.emit(self.selected() or ""))
        self.import_button = QPushButton("Import Style…")
        self.import_button.clicked.connect(self.importRequested)
        self.fonts_button = QPushButton("Fonts and Licences…")
        self.fonts_button.clicked.connect(self.fontsRequested)
        self.save_skill_button = QPushButton("Save My Last Edit as a Skill…")
        self.save_skill_button.setToolTip(SAVE_SKILL_TIP)
        self.save_skill_button.setAccessibleName("Save My Last Edit as a Skill")
        self.save_skill_button.clicked.connect(self._save_edit_as_skill)
        for button in (self.export_button, self.import_button, self.fonts_button, self.save_skill_button):
            share_buttons.addWidget(button)
        share.add_layout(share_buttons)
        right_layout.addWidget(share)
        buttons = FlowLayout()
        self.compare_button = QPushButton("Compare My Timeline")
        self.compare_button.setProperty("primary", True)
        self.compare_button.clicked.connect(lambda: self.compareRequested.emit(self.selected() or ""))
        self.log_button = QPushButton("Decision Log…")
        self.log_button.clicked.connect(self.logRequested)
        buttons.addWidget(self.compare_button)
        buttons.addWidget(self.log_button)
        right_layout.addLayout(buttons)
        right_layout.addStretch(1)
        right_scroll.setWidget(right)
        splitter.addWidget(right_scroll)
        splitter.setStretchFactor(1, 1)
        layout.addWidget(splitter, 1)
        self.buttons = {"references": self.references_button, "video": self.video_button,
                        "timeline": self.timeline_button, "folder": self.folder_button,
                        "compare": self.compare_button, "log": self.log_button, "export": self.export_button,
                        "import": self.import_button, "fonts": self.fonts_button,
                        "read_notes": self.read_notes_button, "save_notes": self.save_notes_button}
        for key, button in self.buttons.items():
            button.setToolTip(catalog_tip(CATALOG_IDS[key]))
            button.setAccessibleName(button.text().rstrip("…"))
        self._memory_attached = False
        self.refresh()

    def _group(self, key: str, title: str, caption: str) -> ui_kit.CollapsibleGroup:
        group = ui_kit.CollapsibleGroup(title, caption, key=f"learn.{key}", memory=self.memory)
        self.groups[key] = group
        return group

    def showEvent(self, event) -> None:
        """The first show attaches the shared panel memory to the window's data folder (found up the parent
        chain), so the groups open as they were last time."""
        super().showEvent(event)
        if self._memory_attached:
            return
        self._memory_attached = True
        widget = self.parent()
        while widget is not None:
            data_dir = getattr(widget, "data_dir", None)
            if data_dir is not None and self.memory.path is None:
                from pathlib import Path
                self.memory.attach(Path(data_dir) / "panels.json")
                return
            widget = widget.parent()

    def _store(self):
        return self._store_factory()

    def _save_edit_as_skill(self) -> None:
        """The window's handler when it connected one; otherwise the review dialog for the window this panel is in
        (the first parent with an editor and a skill library)."""
        from PySide6.QtCore import QMetaMethod
        if self.isSignalConnected(QMetaMethod.fromSignal(self.saveEditAsSkillRequested)):
            self.saveEditAsSkillRequested.emit()
            return
        widget = self.parent()
        while widget is not None and not (hasattr(widget, "editor") and hasattr(widget, "skill_store")):
            widget = widget.parent()
        if widget is None:
            self.statusMessage.emit("Open a project to save its edit as a skill.")
            return
        from skill_capture_dialog import open_for_window
        saved = open_for_window(widget, self)
        if saved is not None:
            self.statusMessage.emit(f"Saved the skill \"{saved.name}\"; Auto Edit follows it for its goals.")

    def teach_style(self):
        """Teach a Style...: the dialog with the Learn styles as references and the window's models for the open
        video (style_teacher.window_models: by its Local / Paid / Mixed mode; rules only without a window). A
        saved style is selected in the list. Returns the dialog (None when the styles could not be read)."""
        import style_teacher
        try:
            store = self._store()
            names = store.names()
        except (OSError, ValueError) as error:
            self.statusMessage.emit(f"Style profiles could not be read: {error}")
            return None
        widget = self.parent()
        while widget is not None and not hasattr(widget, "auto_edit"):
            widget = widget.parent()
        models = style_teacher.window_models(widget)
        dialog = TeachStyleDialog(self, store=store, references=names, models=models)
        self._teach_dialog = dialog
        if dialog.exec() == QDialog.DialogCode.Accepted and dialog.saved:
            self.refresh(dialog.saved["name"])
            self.statusMessage.emit(f"Saved your style '{dialog.saved['name']}' (version {dialog.saved['version']}). "
                                    "Name it in Complete Edit's line, or pick it there.")
        return dialog

    def selected(self) -> str | None:
        item = self.profiles.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item is not None else None

    def refresh(self, select: str | None = None) -> None:
        """Reload the profiles (after learning, notes or a version change), keeping the selection."""
        keep = select or self.selected()
        try:
            names = self._store().names()
        except (OSError, ValueError) as error:
            names = []
            self.statusMessage.emit(f"Style profiles could not be read: {error}")
        self.profiles.blockSignals(True)
        self.profiles.clear()
        for name in names:
            item = QListWidgetItem(name)
            item.setData(Qt.ItemDataRole.UserRole, name)
            self.profiles.addItem(item)
        self.profiles.blockSignals(False)
        self.empty_hint.setVisible(not names)
        if names:
            self.profiles.setCurrentRow(names.index(keep) if keep in names else 0)
        self._show_selected()

    def _show_selected(self) -> None:
        name = self.selected()
        while self.details.rowCount():
            self.details.removeRow(0)
        self.version_combo.clear()
        for widget in (self.version_combo, self.activate_button, self.notes, self.save_notes_button, self.compare_button,
                       self.dna_editor, self.read_notes_button, self.export_button):
            widget.setEnabled(name is not None)
        if name is None:
            self.chart.set_lengths([])
            self.report.setText("")
            self.notes.setPlainText("")
            return
        store = self._store()
        try:
            active = store.active(name)
            versions = store.versions(name)
            notes = store.notes(name)
            dna = store.style_dna(name)
            following = store.auto_edit_style() == name
        except (OSError, ValueError) as error:
            self.statusMessage.emit(f"'{name}' could not be read: {error}")
            return
        self.dna_editor.set_dna(dna)
        self.dna_editor.set_following(following)
        self.dna_editor.say("")
        profile = active.get("profile", {})
        for label, value in profile_rows(profile):
            text = QLabel(value)
            text.setWordWrap(True)
            self.details.addRow(label, text)
        self.chart.set_lengths(profile.get("shot_lengths_ms", []))
        failures = profile.get("failures")
        self.report.setText(learn_report(profile, versions=len(versions), notes=notes,
                                         failures=len(failures) if isinstance(failures, (dict, list)) else 0))
        for version in versions:
            marker = "  (active)" if version["number"] == active["number"] else ""
            self.version_combo.addItem(f"v{version['number']}  {version['created']}  {version.get('note', '')}{marker}",
                                       version["number"])
        self.version_combo.setCurrentIndex(max(0, self.version_combo.findData(active["number"])))
        self.notes.setPlainText(notes)

    def _activate_version(self) -> None:
        name, number = self.selected(), self.version_combo.currentData()
        if name is None or number is None:
            return
        try:
            self._store().rollback(name, number)
        except (OSError, ValueError) as error:
            self.statusMessage.emit(f"Version not changed: {error}")
            return
        self.statusMessage.emit(f"Style '{name}' now uses version {number} (written in the decision log).")
        self.refresh(name)

    def _save_notes(self) -> None:
        name = self.selected()
        if name is None:
            return
        try:
            self._store().set_notes(name, self.notes.toPlainText())
        except (OSError, ValueError) as error:
            self.statusMessage.emit(f"Notes not saved: {error}")
            return
        self.statusMessage.emit(f"Notes saved for '{name}' (written in the decision log).")

    # ----- Style DNA (style_dna.py)
    def _save_dna(self, dna: dict) -> None:
        name = self.selected()
        if name is None:
            return
        try:
            number = self._store().save_style_dna(name, dna)
        except (OSError, ValueError) as error:
            self.dna_editor.say(f"Not saved: {error}")
            return
        self.refresh(name)
        self.dna_editor.say(f"Saved as version {number} of '{name}'; the earlier versions are kept.")
        self.statusMessage.emit(f"Style DNA of '{name}' saved as version {number} (written in the decision log).")

    def _save_as_style(self, dna: dict) -> None:
        """Save as Style: these settings and the notes as a NEW style with its own name (P10); this one stays."""
        from PySide6.QtWidgets import QInputDialog
        name = self.selected()
        if name is None:
            return
        new_name, accepted = QInputDialog.getText(self, "Save as Style", "Name of the new style:",
                                                  text=f"{name} (copy)"[:80])
        if not accepted or not new_name.strip():
            return
        try:
            created = self._store().save_as_style(name, new_name, dna, notes=self.notes.toPlainText())
        except (OSError, ValueError) as error:
            self.dna_editor.say(f"Not saved: {error}")
            return
        self.refresh(created)
        self.dna_editor.say(f"Saved as the new style '{created}'; '{name}' did not change.")
        self.statusMessage.emit(f"New style '{created}' made from '{name}' (written in the decision log).")

    def _notes_changed(self) -> None:
        from style_dna import comment_overrides
        self.dna_editor.set_overrides(comment_overrides(self.notes.toPlainText()))

    def show_proposal(self, name: str, dna: dict, changed: dict) -> None:
        """Settings an AI read from the notes: shown in the editor and marked, NOT saved (the owner saves)."""
        if self.selected() != name:
            self.refresh(name)
        self.dna_editor.set_dna(dna)
        self.dna_editor.set_overrides(changed)
        self.dna_editor.say(f"Your notes set {len(changed)} setting{'s' if len(changed) != 1 else ''} (marked). "
                            "Nothing is saved yet: check them, then Save as New Version or Save as Style."
                            if changed else "The notes did not set any setting.")

    def _derive_dna(self) -> None:
        name = self.selected()
        if name is None:
            return
        from style_dna import derive
        try:
            profile = self._store().active(name)["profile"]
        except (OSError, ValueError) as error:
            self.dna_editor.say(f"Could not read the style: {error}")
            return
        self.dna_editor.set_dna(derive(profile))
        self.dna_editor.say("Filled from what the style measured. Change anything, then Save as New Version.")

    def _follow(self, following: bool) -> None:
        name = self.selected()
        if name is None:
            return
        try:
            self._store().set_auto_edit_style(name if following else None)
        except (OSError, ValueError) as error:
            self.dna_editor.say(f"Not changed: {error}")
            return
        self.statusMessage.emit(f"Auto Edit now follows the style '{name}'." if following
                                else "Auto Edit follows no style now.")


class ReferencesDialog(QDialog):
    """Learn one style from many references (P07 / P09): 10-15 videos (up to 25; fewer allowed with a note),
    optional pictures for the look, optional written instructions. ``values()`` gives (name, videos, pictures,
    instructions) after Learn."""

    def __init__(self, parent=None, *, name: str = "", existing=()):
        super().__init__(parent)
        from style_profiles import MAX_REFERENCE_PICTURES, MAX_REFERENCE_VIDEOS
        self.max_videos, self.max_pictures = MAX_REFERENCE_VIDEOS, MAX_REFERENCE_PICTURES
        self.existing = {item.casefold() for item in existing}
        self.setWindowTitle("Learn a Style from Many References")
        self.resize(620, 620)
        layout = QVBoxLayout(self)
        layout.addWidget(ui_kit.hint("Choose 10-15 videos edited the way you like (up to 25). Each video is "
                                     "measured on this PC: its cuts, shot lengths and rhythm. Pictures add a look "
                                     "(colours, brightness, framing). Your written instructions win over what the "
                                     "videos show."))
        form = QFormLayout()
        self.name_edit = QLineEdit(name[:80])
        self.name_edit.setMaxLength(80)
        self.name_edit.setAccessibleName("Style name")
        self.name_edit.textChanged.connect(self._update)
        form.addRow("Style name", self.name_edit)
        layout.addLayout(form)
        layout.addWidget(ui_kit.section_title("Reference videos"))
        self.videos = QListWidget()
        self.videos.setAccessibleName("Reference videos")
        self.videos.setSelectionMode(QListWidget.SelectionMode.ExtendedSelection)
        layout.addWidget(self.videos, 2)
        row = FlowLayout()
        self.add_videos_button = QPushButton("Add Videos…")
        self.add_videos_button.clicked.connect(self._add_videos)
        self.add_folder_button = QPushButton("Add a Folder…")
        self.add_folder_button.setToolTip("Every video in a folder (one creator's videos, for example).")
        self.add_folder_button.clicked.connect(self._add_folder)
        self.remove_videos_button = QPushButton("Remove")
        self.remove_videos_button.clicked.connect(lambda: self._remove(self.videos))
        for button in (self.add_videos_button, self.add_folder_button, self.remove_videos_button):
            row.addWidget(button)
        layout.addLayout(row)
        self.count_note = ui_kit.caption()
        layout.addWidget(self.count_note)
        self.showcase_box = QCheckBox("These are Raw / Edit showcase videos: measure only the edited part")
        self.showcase_box.setAccessibleName("Showcase videos")
        self.showcase_box.setToolTip("Tick this when each video shows the raw clip beside the edit (or a collage of "
                                     "phone frames, or a timeline strip). Cutroom finds the part that moves most "
                                     "and measures only that part.")
        layout.addWidget(self.showcase_box)
        layout.addWidget(ui_kit.section_title("Pictures for the look (optional)"))
        self.pictures = QListWidget()
        self.pictures.setAccessibleName("Reference pictures")
        self.pictures.setSelectionMode(QListWidget.SelectionMode.ExtendedSelection)
        self.pictures.setMaximumHeight(90)
        layout.addWidget(self.pictures)
        row = FlowLayout()
        self.add_pictures_button = QPushButton("Add Pictures…")
        self.add_pictures_button.clicked.connect(self._add_pictures)
        self.remove_pictures_button = QPushButton("Remove")
        self.remove_pictures_button.clicked.connect(lambda: self._remove(self.pictures))
        row.addWidget(self.add_pictures_button)
        row.addWidget(self.remove_pictures_button)
        layout.addLayout(row)
        layout.addWidget(ui_kit.section_title("Written instructions (optional)"))
        self.instructions = QPlainTextEdit()
        self.instructions.setAccessibleName("Written instructions")
        self.instructions.setPlaceholderText("For example: fast cuts, but let the Quran recitation breathe; captions "
                                             "at the top in yellow; no B-roll.")
        self.instructions.setMaximumHeight(100)
        layout.addWidget(self.instructions)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Learn")
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self._update()

    def _paths(self, widget) -> list[str]:
        return [widget.item(i).data(Qt.ItemDataRole.UserRole) for i in range(widget.count())]

    def add_files(self, widget, paths, limit: int) -> int:
        """Add files (no duplicates, at most ``limit`` in all); returns how many were left out over the limit."""
        from pathlib import Path
        have = {path.casefold() for path in self._paths(widget)}
        left_out = 0
        for path in paths:
            if str(path).casefold() in have:
                continue
            if widget.count() >= limit:
                left_out += 1
                continue
            item = QListWidgetItem(Path(path).name)
            item.setToolTip(str(path))
            item.setData(Qt.ItemDataRole.UserRole, str(path))
            widget.addItem(item)
            have.add(str(path).casefold())
        self._update()
        return left_out

    def _add_videos(self) -> None:
        from PySide6.QtWidgets import QFileDialog
        paths, _filter = QFileDialog.getOpenFileNames(
            self, "Reference Videos", "", "Videos (*.mp4 *.mov *.mkv *.avi *.m4v *.webm *.mts *.m2ts *.ogv)",
            options=QFileDialog.Option.DontUseNativeDialog)
        self._said_left_out(self.add_files(self.videos, paths, self.max_videos), self.max_videos, "videos")

    def _add_folder(self) -> None:
        from pathlib import Path
        from PySide6.QtWidgets import QFileDialog
        from style_profiles import VIDEO_SUFFIXES
        folder = QFileDialog.getExistingDirectory(self, "Folder of Reference Videos", "",
                                                  QFileDialog.Option.DontUseNativeDialog)
        if not folder:
            return
        try:
            paths = sorted(str(p) for p in Path(folder).iterdir() if p.is_file() and p.suffix.lower() in VIDEO_SUFFIXES)
        except OSError as error:
            self.count_note.setText(f"The folder could not be read: {error}")
            return
        if not self.name_edit.text().strip():
            self.name_edit.setText(Path(folder).name[:80])
        self._said_left_out(self.add_files(self.videos, paths, self.max_videos), self.max_videos, "videos")

    def _add_pictures(self) -> None:
        from PySide6.QtWidgets import QFileDialog
        paths, _filter = QFileDialog.getOpenFileNames(
            self, "Reference Pictures", "", "Pictures (*.jpg *.jpeg *.png *.bmp *.webp *.tif *.tiff)",
            options=QFileDialog.Option.DontUseNativeDialog)
        self._said_left_out(self.add_files(self.pictures, paths, self.max_pictures), self.max_pictures, "pictures")

    def _said_left_out(self, left_out: int, limit: int, what: str) -> None:
        if left_out:
            self.count_note.setText(f"A style takes at most {limit} {what}; {left_out} were not added.")

    def _remove(self, widget) -> None:
        for item in widget.selectedItems():
            widget.takeItem(widget.row(item))
        self._update()

    def _update(self) -> None:
        from style_profiles import reference_note
        count = self.videos.count()
        name = self.name_edit.text().strip()
        if not count:
            words = "Add at least one video. 10-15 give a steady style."
        else:
            words = f"{count} video{'s' if count != 1 else ''} of at most {self.max_videos}. " + (
                reference_note(count) or "Enough for a steady style.")
        if name.casefold() in self.existing:
            words += f" '{name}' exists: what you learn becomes its new version (the old versions stay)."
        self.count_note.setText(words)
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(bool(count and name))

    def values(self) -> tuple[str, list[str], list[str], str]:
        return (self.name_edit.text().strip(), self._paths(self.videos), self._paths(self.pictures),
                self.instructions.toPlainText().strip())

    def showcase(self) -> bool:
        """Whether the videos are Raw / Edit showcases (style_references.learn's ``showcase``)."""
        return self.showcase_box.isChecked()


class FontsDialog(QDialog):
    """Every installed font and what its licence allows (Q19). A font not known to allow embedding and sharing
    carries a warning; packages carry only the fonts without one."""

    def __init__(self, rows: list[dict], parent=None):
        super().__init__(parent)
        import ui_icons
        self.setWindowTitle("Fonts and Their Licences")
        self.resize(820, 560)
        self.rows = rows
        layout = QVBoxLayout(self)
        warned = sum(1 for row in rows if row["warning"])
        layout.addWidget(ui_kit.hint(
            f"{len(rows)} fonts; {warned} carry a warning. Cutroom reads each font file: the font maker's embedding "
            "flags (the OS/2 table's fsType) and the licence text in the file (name table). Only a font whose "
            "licence is known to allow sharing goes into a style package; the others travel as a name with an "
            "alternative."))
        filters = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Find a font")
        self.search.setAccessibleName("Find a font")
        self.search.textChanged.connect(self._filter)
        self.only_warnings = QCheckBox("Only fonts with a warning")
        self.only_warnings.toggled.connect(self._filter)
        filters.addWidget(self.search, 1)
        filters.addWidget(self.only_warnings)
        layout.addLayout(filters)
        self.table = QTableWidget(len(rows), 4)
        self.table.setHorizontalHeaderLabels(["Font", "Sharing", "What its licence allows", "Alternative"])
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.verticalHeader().setVisible(False)
        warning = ui_icons.icon("triangle-alert", "state.warning")
        allowed = ui_icons.icon("circle-check", "state.ok")
        for index, row in enumerate(rows):
            font = QTableWidgetItem(row["family"])
            font.setToolTip("\n".join(row["files"]) or "No font file found")
            sharing = QTableWidgetItem(warning if row["warning"] else allowed,
                                       "Warning" if row["warning"] else "May be shared")
            words = QTableWidgetItem(row["words"])
            words.setToolTip(row["words"])
            for column, item in enumerate((font, sharing, words, QTableWidgetItem(row["alternative"]))):
                self.table.setItem(index, column, item)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        layout.addWidget(self.table, 1)
        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close.rejected.connect(self.reject)
        layout.addWidget(close)

    def _filter(self, *_args) -> None:
        text = self.search.text().strip().casefold()
        for index, row in enumerate(self.rows):
            hidden = (text and text not in row["family"].casefold()) or (self.only_warnings.isChecked()
                                                                         and not row["warning"])
            self.table.setRowHidden(index, bool(hidden))


__all__ = ["BUCKETS", "CATALOG_IDS", "FontsDialog", "LearnPanel", "ReferencesDialog", "ShotLengthChart",
           "bucket_counts", "catalog_tip", "learn_report", "profile_rows"]


class TeachStyleDialog(QDialog):
    """Teach a Style (style_teacher.py): the owner's words (and, optionally, a Learn style as the reference and
    example frames) broken down into a table "What I understood / Tool / Value / How sure"; any line can be
    corrected in his own words; Save Style keeps it as his named style (a new version). ``saved`` holds the
    result of the save."""

    COLUMNS = ("What I understood", "Tool", "Value", "How sure")

    def __init__(self, parent=None, *, store=None, references=(), models=None, folder=None):
        super().__init__(parent)
        from pathlib import Path
        import ui_icons
        self.setWindowTitle("Teach a Style")
        self.resize(900, 640)
        self.store = store
        self.models = dict(models or {})
        self.folder = Path(folder) if folder is not None else (
            Path(store.path).parent.parent / "styles" if store is not None else None)
        self.breakdown = None
        self.saved: dict | None = None
        self._job = None
        layout = QVBoxLayout(self)
        layout.addWidget(ui_kit.hint("Say how the edit should look, in your own words (English, Roman Urdu or "
                                     "Urdu). Cutroom breaks it into parts, shows the tool for each, and you can "
                                     "correct any line before you save."))
        form = QFormLayout()
        self.name = QLineEdit()
        self.name.setAccessibleName("Style name")
        self.name.setMaxLength(80)
        self.name.setPlaceholderText("For example: My Clean Cards")
        form.addRow("Name", self.name)
        self.reference = QComboBox()
        self.reference.setAccessibleName("Reference style")
        self.reference.addItem("No reference video", "")
        for name in references:
            self.reference.addItem(f"Learned from: {name}", name)
        self.reference.setToolTip("A style Learn measured from your reference video: its pace and transitions are "
                                  "used where your words do not say them. Learn a reference video first.")
        form.addRow("Reference", self.reference)
        layout.addLayout(form)
        self.description = QPlainTextEdit()
        self.description.setAccessibleName("Style description")
        self.description.setPlaceholderText("For example: clean cards on dark teal, bold condensed type with a red "
                                            "script accent, a change every second, text behind the person.\n"
                                            "Ya: tez editing, har 2 second mein kuch badle, bade Urdu captions.")
        self.description.setMaximumHeight(96)
        layout.addWidget(self.description)
        pictures = QHBoxLayout()
        self.pictures = QListWidget()
        self.pictures.setAccessibleName("Example frames")
        self.pictures.setMaximumHeight(52)
        pictures.addWidget(self.pictures, 1)
        self.add_pictures_button = QPushButton("Add Frames…")
        self.add_pictures_button.setToolTip("Pictures from the reference video (optional): their colours are "
                                            "measured on this PC; a seeing AI looks at them only when this "
                                            "video's AI mode allows it.")
        self.add_pictures_button.clicked.connect(self._add_pictures)
        pictures.addWidget(self.add_pictures_button)
        layout.addLayout(pictures)
        videos = QHBoxLayout()
        self.videos = QListWidget()
        self.videos.setAccessibleName("Reference videos to measure")
        self.videos.setMaximumHeight(52)
        videos.addWidget(self.videos, 1)
        self.add_videos_button = QPushButton("Add Reference Videos…")
        self.add_videos_button.setToolTip(REFERENCE_VIDEOS_TIP)
        self.add_videos_button.setAccessibleName("Add Reference Videos")
        self.add_videos_button.clicked.connect(self._add_videos)
        videos.addWidget(self.add_videos_button)
        layout.addLayout(videos)
        row = QHBoxLayout()
        self.break_button = QPushButton("Break It Down")
        self.break_button.setProperty("primary", True)
        self.break_button.setIcon(ui_icons.icon("wand-sparkles", "text.on_accent"))
        self.break_button.clicked.connect(self.break_down)
        row.addWidget(self.break_button)
        self.status = ui_kit.caption(self.models.get("note", ""))
        row.addWidget(self.status, 1)
        layout.addLayout(row)
        self.table = QTableWidget(0, len(self.COLUMNS))
        self.table.setAccessibleName("What Cutroom understood")
        self.table.setHorizontalHeaderLabels(list(self.COLUMNS))
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.setWordWrap(True)
        header = self.table.horizontalHeader()
        for column, mode in enumerate((QHeaderView.ResizeMode.Stretch, QHeaderView.ResizeMode.Stretch,
                                       QHeaderView.ResizeMode.Stretch, QHeaderView.ResizeMode.ResizeToContents)):
            header.setSectionResizeMode(column, mode)
        self.table.cellDoubleClicked.connect(lambda row_index, _column: self.ask_correction(row_index))
        layout.addWidget(self.table, 1)
        self.notes = ui_kit.hint("")
        self.notes.setAccessibleName("Notes about the breakdown")
        self.notes.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.notes)
        bottom = QHBoxLayout()
        self.correct_button = QPushButton("Correct This Line…")
        self.correct_button.setIcon(ui_icons.icon("pen"))
        self.correct_button.setToolTip("Write how the chosen line should be, in your own words (\"none\" turns it "
                                       "off).")
        self.correct_button.clicked.connect(lambda: self.ask_correction(self.table.currentRow()))
        bottom.addWidget(self.correct_button)
        bottom.addStretch(1)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        self.buttons.button(QDialogButtonBox.StandardButton.Save).setText("Save Style")
        self.buttons.accepted.connect(self.save)
        self.buttons.rejected.connect(self.reject)
        bottom.addWidget(self.buttons)
        layout.addLayout(bottom)
        self.name.textChanged.connect(self._update)
        self._update()

    def _update(self) -> None:
        ready = self.breakdown is not None and bool(self.name.text().strip()) and self._job is None
        self.buttons.button(QDialogButtonBox.StandardButton.Save).setEnabled(ready)
        self.correct_button.setEnabled(self.breakdown is not None and self._job is None)
        self.break_button.setEnabled(self._job is None)
        self.add_videos_button.setEnabled(self._job is None)

    def _add_pictures(self) -> None:
        from PySide6.QtWidgets import QFileDialog
        paths, _filter = QFileDialog.getOpenFileNames(self, "Add Frames", "",
                                                      "Pictures (*.png *.jpg *.jpeg *.webp *.bmp)")
        for path in paths[:max(0, 8 - self.pictures.count())]:
            self.pictures.addItem(path)

    def frames(self) -> list[str]:
        return [self.pictures.item(index).text() for index in range(self.pictures.count())]

    def _add_videos(self) -> None:
        from PySide6.QtWidgets import QFileDialog
        paths, _filter = QFileDialog.getOpenFileNames(
            self, "Reference Videos", "", "Videos (*.mp4 *.mov *.mkv *.avi *.m4v *.webm *.mts *.m2ts *.ogv)",
            options=QFileDialog.Option.DontUseNativeDialog)
        self.add_reference_videos(paths)

    def add_reference_videos(self, paths) -> int:
        """Add reference videos to measure (no duplicates, at most MAX_REFERENCE_VIDEOS); how many were added."""
        from style_profiles import MAX_REFERENCE_VIDEOS
        have = {path.casefold() for path in self.reference_videos()}
        added = 0
        for path in paths:
            if str(path).casefold() in have or self.videos.count() >= MAX_REFERENCE_VIDEOS:
                continue
            self.videos.addItem(str(path))
            have.add(str(path).casefold())
            added += 1
        return added

    def reference_videos(self) -> list[str]:
        return [self.videos.item(index).text() for index in range(self.videos.count())]

    def _arguments(self) -> dict:
        return {"reference": self._reference(), "frames": self.frames(), "model": self.models.get("model"),
                "vision": self.models.get("vision"), "mode": self.models.get("mode", "local"),
                "vision_side": self.models.get("vision_side", "local")}

    def teach_now(self, progress=None, cancel_event=None):
        """The breakdown (style_teacher.teach) of the words, with the reference videos measured on this PC first
        (style_references: pace, graphics, colours, captions, zooms) - every part the words do not speak about
        comes from them. Runs on the calling thread (break_down calls it on a worker thread)."""
        import style_references
        import style_teacher
        arguments = self._arguments()
        videos = self.reference_videos()
        if videos:
            result = style_references.learn(videos, cancel_event=cancel_event, progress=progress)
            measures = [profile["brain"] for profile in result["per_video"].values()]
            if not measures:
                raise ValueError("None of the reference videos could be measured: "
                                 + "; ".join(f"{name}: {why}" for name, why in result["failures"].items()))
            arguments["measured"] = style_references.pool(measures)
        return style_teacher.teach(self.description.toPlainText(), **arguments)

    def _reference(self) -> dict | None:
        name = self.reference.currentData()
        if not name or self.store is None:
            return None
        try:
            return self.store.active(name)["profile"]
        except (OSError, ValueError):
            return None

    def break_down(self) -> None:
        """Read the words: by rules only on this thread; with a model, the reading runs on a worker thread and the
        table fills when it is done."""
        arguments = self._arguments()
        if arguments["model"] is None and arguments["vision"] is None and not self.reference_videos():
            try:
                self.show_breakdown(self.teach_now())
            except ValueError as error:
                self.status.setText(str(error))
            return
        import threading
        from PySide6.QtCore import QTimer
        result: dict = {}
        said: list = []

        def work():
            try:
                result["value"] = self.teach_now(progress=lambda _percent, words: said.append(words))
            except Exception as error:  # noqa: BLE001 - shown in the dialog.
                result["error"] = error
        self._job = threading.Thread(target=work, daemon=True)
        self.status.setText("Measuring the reference videos on this PC…" if self.reference_videos()
                            else "Reading your words…")
        self._update()
        self._job.start()

        def poll():
            if self._job is not None and self._job.is_alive():
                if said:
                    self.status.setText(said[-1])
                QTimer.singleShot(100, poll)
                return
            self._job = None
            self._update()
            if "error" in result:
                self.status.setText(f"Not read: {result['error']}")
            elif "value" in result:
                self.show_breakdown(result["value"])
        QTimer.singleShot(100, poll)

    def show_breakdown(self, breakdown) -> None:
        import style_teacher
        self.breakdown = breakdown
        rows = style_teacher.rows(breakdown)
        self.table.setRowCount(len(rows))
        muted = theme_color("text.muted")
        for index, row in enumerate(rows):
            for column, key in enumerate(("understood", "tool", "value", "sure")):
                item = QTableWidgetItem(row[key])
                item.setData(Qt.ItemDataRole.UserRole, row["key"])
                if row["note"]:
                    item.setToolTip(row["note"])
                if row["source"] == "base style":
                    item.setForeground(muted)
                self.table.setItem(index, column, item)
        self.table.resizeRowsToContents()
        lines = [f"Starts from the style: {style_teacher.base_title(breakdown.base)}."]
        lines += [f"Not possible yet: \"{entry['words']}\" - {entry['why']}" for entry in breakdown.not_possible]
        lines += [f"Not understood: \"{part}\" - correct a line or say it in other words."
                  for part in breakdown.unread]
        lines += [row["note"] for row in rows if row["note"] and row["key"] != "restrictions"]
        lines += list(breakdown.notes)
        self.notes.setText("\n".join(lines))
        self.status.setText("Grey lines keep the base style's value (you did not say). Double-click a line to "
                            "correct it.")
        self._update()

    def ask_correction(self, row_index: int) -> None:
        from PySide6.QtWidgets import QInputDialog
        import style_teacher
        if self.breakdown is None or row_index < 0 or self.table.item(row_index, 0) is None:
            return
        key = self.table.item(row_index, 0).data(Qt.ItemDataRole.UserRole)
        words, accepted = QInputDialog.getText(self, "Correct This Line", f"{style_teacher.LABELS[key]} - how "
                                               f"should it be? (for example: {style_teacher.EXAMPLES.get(key)})")
        if accepted and words.strip():
            self.correct(key, words)

    def correct(self, key: str, words: str) -> bool:
        """One line corrected in the owner's words (style_teacher.correct); False with the reason shown when the
        words were not understood."""
        import style_teacher
        try:
            self.show_breakdown(style_teacher.correct(self.breakdown, key, words, model=self.models.get("model")))
        except ValueError as error:
            self.status.setText(str(error))
            return False
        self.status.setText(f"Changed: {style_teacher.LABELS[key]}.")
        return True

    def save(self) -> None:
        import style_teacher
        if self.breakdown is None or self.folder is None:
            return
        try:
            self.saved = style_teacher.TaughtStyles(self.folder).save(self.name.text(), self.breakdown,
                                                                      profiles=self.store)
        except (OSError, ValueError) as error:
            self.status.setText(f"Not saved: {error}")
            return
        self.accept()
