"""The Publish panel's composer for this video, its final approval and the publish queue (PySide6; decisions S02,
S03, Q10, Q11; docs/PUBLISHING.md section 9), and the Instagram / Facebook setup box.

``ReleaseBox`` (top of the panel) is one page per video with its steps in order and a strip that shows each step's
state (waiting, now, done, needs a fix): 1 Intent - "What happens with this video when it is finished?" (Export
only, Publish when I approve, Schedule for a time, with the time); 2 Platforms (YouTube, TikTok, Instagram,
Facebook; Save keeps the choice, Get it ready exports, writes each platform's texts - the video's AI mode, or this
PC - and checks them); 3 Texts (the finished video with Play, each platform's title, caption / description and
hashtags, editable); 4 Checks (each platform's open findings with "Upload anyway" where allowed); 5 Approve (the
export audit's record with the owner's override, where and when it goes, who can see it, the AI-made label and the
reminders to do in YouTube Studio, ONE button). The intent step also keeps, per video, who can see it (private by
default) and the AI-made label (automatic, yes or no). After the approval the queue
does the rest without asking again: every item with its state, Retry and Cancel; a timer runs what is due, one at
a time, and keeps Windows awake (job_queue.KeepAwake) while something runs or is due within the hour.

``MetaSetupBox``: "Waiting for your Meta accounts", the three things the owner needs (a Facebook Page, an Instagram
professional account linked to it, his own Meta developer app) with how to make each, ticks he sets when done, the
app keys and Meta for Developers in the browser.

The logic is ``pub.releases`` (release.py), taken from the panel's ``pub``; nothing here imports it. Slow work runs
through the panel's jobs; every refusal is a sentence.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QDateTime, Qt, QTimer, QUrl
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QDateTimeEdit, QFileDialog, QGroupBox,
                               QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QPlainTextEdit,
                               QPushButton, QRadioButton, QSpinBox, QVBoxLayout, QWidget)

import ui_kit

PLATFORM_TITLES = {"youtube": "YouTube", "tiktok": "TikTok", "instagram": "Instagram (by hand for now)",
                   "facebook": "Facebook (by hand for now)"}
INTENT_TITLES = {"export": "Export only", "now": "Publish when I approve", "schedule": "Schedule for a time"}
PRIVACY_CHOICES = (("Private (only you)", "private"), ("Unlisted (anyone with the link)", "unlisted"),
                   ("Public (everyone)", "public"))
AI_CHOICES = (("Automatic", "auto"), ("Yes: realistic AI-made media", "yes"), ("No", "no"))
PRIVACY_HINT = ("Who can see it. Private is the default. YouTube uses your choice (since 2 November 2026 your own "
                "app may publish public videos); TikTok keeps it private until its app audit passes.")
AI_HINT = ("AI-made media: Yes when the video shows realistic pictures, video or voice made by AI; YouTube and TikTok "
           "then show an AI label. Captions, cuts, colour and noise removal do not count. Automatic sets it when a "
           "generated picture from the Asset Hub is on the timeline.")
SETUP_SHORT = {"page": "Facebook Page", "instagram": "Instagram professional account", "app": "Meta developer app"}
# Who recorded a source (originality.OWNERSHIP_CHOICES; not set counts as another scholar's talk, question 97).
OWNERSHIP_CHOICES = (("Not set (counted as another scholar's talk)", ""), ("My own recording", "own"),
                     ("Another scholar's talk - with permission", "permission"), ("Another scholar's talk", "other"))
# Internal linking (linking.py): the languages of titles and caption tracks (owner question 14: no Hindi for now).
LANGUAGE_CHOICES = (("Language: not set", ""), ("Urdu", "ur"), ("Arabic", "ar"), ("English", "en"))
LINKS_HINT = ("For YouTube: a Short links its full Bayan, the full Bayan lists its Shorts, a series links its parts. "
              "End screens, cards and pinned comments are set in YouTube Studio: the approval lists them for you.")
STEPS = ("Intent", "Platforms", "Texts", "Checks", "Approve")
NEXT_WORDS = {  # The step that is "now", in one sentence under the strip.
    "Intent": "Next: choose what happens with this video when it is finished.",
    "Platforms": "Next: tick the platforms, then Save and Get it ready.",
    "Texts": "Next: press Get it ready; the video is exported and its texts written for you to check.",
    "Checks": "Next: fix what the checks found, or tick Upload anyway where that is allowed.",
    "Approve": "Next: read the audit's record and approve once; the queue does the rest.",
}
TICK_MS = 30_000                   # The queue looks for due items every 30 seconds.
ROLE = Qt.ItemDataRole.UserRole


def _hint(text: str) -> QLabel:
    label = QLabel(text)
    label.setWordWrap(True)
    label.setProperty("role", "caption")
    return label


def _fit(root: QWidget) -> None:
    """Widgets added after the panel measured itself ask no more width than the docked panel's 360 px allow: a
    wrapped label 200 px, a check box its text in the app's font."""
    for label in root.findChildren(QLabel):
        if label.wordWrap():
            label.setMinimumWidth(min(label.minimumSizeHint().width(), 200))
    for box in root.findChildren(QCheckBox):
        box.setMinimumWidth(min(box.minimumSizeHint().width(), len(box.text()) * 6 + 36))
    for edit in (*root.findChildren(QLineEdit), *root.findChildren(QPlainTextEdit)):
        edit.setMinimumWidth(min(edit.minimumSizeHint().width(), 120))
    # A group laid out before these limits keeps its old (wider) minimum until the event loop runs: lay out again,
    # the innermost first.
    for widget in reversed([root, *root.findChildren(QWidget)]):
        if widget.layout() is not None:
            widget.layout().activate()


def _clock(ms) -> str:
    seconds = max(0, int(ms or 0) // 1000)
    hours, rest = divmod(seconds, 3600)
    minutes, seconds = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes}:{seconds:02d}"


def _keep_awake():
    """The job queue's KeepAwake (Windows' SetThreadExecutionState); None when the core has none."""
    try:
        from job_queue import KeepAwake
    except ImportError:
        return None
    return KeepAwake()


def _step(number: int, title: str) -> QLabel:
    return ui_kit.section_title(f"{number} {title}")


class ReleaseBox(QWidget):
    """The composer of the open video, its approval and the publish queue (see the module's words)."""

    def __init__(self, panel, releases, parent=None):
        super().__init__(parent)
        self.panel = panel
        self.releases = releases
        self.release_id = ""                 # The plan the approval shows.
        self.rows: dict[str, dict] = {}      # platform -> the texts and checks widgets of that platform
        self.shown: dict[str, dict] = {}     # platform -> the texts as shown (to send only what changed)
        self.queue_busy = False
        self.intent_saved = False            # The intent and platforms are kept for this video as shown.
        self.approved = False                # The last plan was approved (the strip says so until a new one).
        self.keep_awake = _keep_awake()
        self.open_external = panel.open_external
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(ui_kit.SPACE[1])
        self.strip = ui_kit.StepStrip(STEPS)
        layout.addWidget(self.strip)
        self.next_note = _hint("")
        self.next_note.setAccessibleName("Next step")
        layout.addWidget(self.next_note)
        layout.addWidget(self._build_intent())
        layout.addWidget(self._build_platforms())
        layout.addWidget(self._build_approval())
        layout.addWidget(self._build_queue())
        self.timer = QTimer(self)
        self.timer.setInterval(TICK_MS)
        self.timer.timeout.connect(self.tick)
        self.timer.start()
        keep = self.keep_awake
        self.destroyed.connect(lambda *_args: keep.release() if keep is not None else None)
        self.update_steps()

    # -- building ---------------------------------------------------------------------------------
    def _build_intent(self) -> QWidget:
        box = QWidget()
        column = QVBoxLayout(box)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(ui_kit.SPACE[0])
        column.addWidget(_step(1, "Intent"))
        self.intent_note = _hint("What happens with this video when it is finished?")
        column.addWidget(self.intent_note)
        self.intent_group = QButtonGroup(box)
        self.intent_buttons: dict[str, QRadioButton] = {}
        for ident in ("export", "now", "schedule"):
            button = QRadioButton(INTENT_TITLES[ident])
            button.setAccessibleName(INTENT_TITLES[ident])
            button.toggled.connect(lambda _on: self._intent_changed())
            self.intent_group.addButton(button)
            self.intent_buttons[ident] = button
            column.addWidget(button)
        self.when = QDateTimeEdit(QDateTime.currentDateTime().addSecs(3600))
        self.when.setDisplayFormat("yyyy-MM-dd HH:mm")
        self.when.setCalendarPopup(True)
        self.when.setAccessibleName("Publish at")
        self.when.setToolTip("When a scheduled video goes out (at least 15 minutes ahead).")
        self.when.dateTimeChanged.connect(lambda _moment: self._changed())
        column.addWidget(self.when)
        column.addWidget(_hint("Who can see it (private unless you choose; TikTok stays private until its audit), "
                               "and whether it shows realistic AI-made media:"))
        self.privacy_combo = self._combo(PRIVACY_CHOICES, "Who can see it", PRIVACY_HINT)
        column.addWidget(self.privacy_combo)
        self.ai_combo = self._combo(AI_CHOICES, "AI-made media", AI_HINT)
        column.addWidget(self.ai_combo)
        return box

    def _combo(self, choices, name: str, hint: str) -> QComboBox:
        """A narrow choice box (the panel docks at 360 px) whose change needs a Save again."""
        combo = QComboBox()
        combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        combo.setMinimumContentsLength(8)
        for title, value in choices:
            combo.addItem(title, value)
        combo.setAccessibleName(name)
        combo.setToolTip(hint)
        combo.currentIndexChanged.connect(lambda _index: self._changed())
        return combo

    def _build_platforms(self) -> QWidget:
        box = QWidget()
        column = QVBoxLayout(box)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(ui_kit.SPACE[0])
        column.addWidget(_step(2, "Platforms"))
        self.platforms_note = _hint("Where it goes. Export only needs no platform.")
        column.addWidget(self.platforms_note)
        self.platform_boxes: dict[str, QCheckBox] = {}
        for ident, title in PLATFORM_TITLES.items():
            tick = QCheckBox(title)
            tick.setAccessibleName(f"Publish to {title}")
            tick.toggled.connect(lambda _on: self._changed())
            self.platform_boxes[ident] = tick
            column.addWidget(tick)
        column.addWidget(self._build_links())
        buttons = QHBoxLayout()
        self.save_button = QPushButton("Save")
        self.save_button.setToolTip("Keeps the choice for this video.")
        self.save_button.clicked.connect(lambda: self.save_intent())
        self.ready_button = QPushButton("Get it ready")
        self.ready_button.setProperty("primary", True)
        self.ready_button.setToolTip("Exports the finished video, writes each platform's texts and checks them. "
                                     "Nothing is uploaded: you approve first.")
        self.ready_button.clicked.connect(lambda: self.get_ready())
        buttons.addWidget(self.save_button)
        buttons.addWidget(self.ready_button)
        column.addLayout(buttons)
        return box

    def _build_links(self) -> QGroupBox:
        """The composer's YouTube links: series, playlist, language, titles in other languages, caption tracks
        (linking.py). Saved with the intent."""
        box = QGroupBox("YouTube links")
        column = QVBoxLayout(box)
        column.setContentsMargins(6, 4, 6, 4)
        column.setSpacing(ui_kit.SPACE[0])
        self.links_note = _hint(LINKS_HINT)
        self.links_note.setAccessibleName("Links of this video")
        column.addWidget(self.links_note)
        row = QHBoxLayout()
        self.series_edit = QLineEdit()
        self.series_edit.setPlaceholderText("Series name (empty: none)")
        self.series_edit.setAccessibleName("Series name")
        self.series_edit.setToolTip("Videos with the same series name link each other as previous and next part.")
        self.series_edit.textChanged.connect(lambda _text: self._changed())
        self.part_spin = QSpinBox()
        self.part_spin.setRange(0, 999)
        self.part_spin.setSpecialValueText("next")
        self.part_spin.setPrefix("Part ")
        self.part_spin.setAccessibleName("Part number")
        self.part_spin.setToolTip("The part number in the series; 'next' gives the next free number.")
        self.part_spin.valueChanged.connect(lambda _value: self._changed())
        row.addWidget(self.series_edit, 1)
        row.addWidget(self.part_spin)
        column.addLayout(row)
        self.playlist_tick = QCheckBox("Add to the series playlist")
        self.language_combo = self._combo(LANGUAGE_CHOICES, "The video's language",
                                          "The language spoken in the video: YouTube's default language, and the "
                                          "language of your caption track.")
        self.captions_tick = QCheckBox("Upload my captions too")
        self.update_tick = QCheckBox("Link it in older videos")
        self.update_tick.setChecked(True)
        for tick, tip in ((self.playlist_tick, "Makes a YouTube playlist once (named like the series) and adds each "
                                                "part to it."),
                          (self.captions_tick, "Sends the captions of the timeline as a YouTube caption track, as "
                                               "they are (the exact text), in the video's language. Nothing is "
                                               "translated."),
                          (self.update_tick, "When this video goes up, the descriptions of the full Bayan, its "
                                             "Shorts or the previous part get a line that links it.")):
            tick.setToolTip(tip)
            tick.setAccessibleName(tick.text())
            tick.toggled.connect(lambda _on: self._changed())
        column.addWidget(self.playlist_tick)
        column.addWidget(self.language_combo)
        column.addWidget(self.captions_tick)
        column.addWidget(self.update_tick)
        column.addWidget(_hint("Titles in other languages (optional; the one in the video's language is the main "
                               "title):"))
        self.local_titles: dict[str, QLineEdit] = {}
        self.local_descriptions: dict[str, QPlainTextEdit] = {}
        for title, code in LANGUAGE_CHOICES[1:]:
            line = QLineEdit()
            line.setPlaceholderText(f"Title in {title}")
            line.setAccessibleName(f"Title in {title}")
            line.textChanged.connect(lambda _text: self._changed())
            text = QPlainTextEdit()
            text.setPlaceholderText(f"Description in {title}")
            text.setAccessibleName(f"Description in {title}")
            text.setFixedHeight(44)
            text.textChanged.connect(self._changed)
            self.local_titles[code], self.local_descriptions[code] = line, text
            column.addWidget(line)
            column.addWidget(text)
        column.addWidget(_hint("A translation (optional; sent only when you tick that you checked it): a caption "
                               "file, or with no file the timeline's translated captions in that language:"))
        row = QHBoxLayout()
        self.track_edit = QLineEdit()
        self.track_edit.setPlaceholderText("SRT or VTT file")
        self.track_edit.setAccessibleName("Translated caption file")
        self.track_edit.textChanged.connect(lambda _text: self._changed())
        browse = QPushButton("Browse...")
        browse.setToolTip("Choose a caption file Captions > Export captions wrote.")
        browse.clicked.connect(self._browse_track)
        row.addWidget(self.track_edit, 1)
        row.addWidget(browse)
        column.addLayout(row)
        self.track_language = self._combo(LANGUAGE_CHOICES, "The caption file's language",
                                          "The language of the translated caption file.")
        column.addWidget(self.track_language)
        self.track_checked = QCheckBox("I checked this translation")
        self.track_checked.setAccessibleName(self.track_checked.text())
        self.track_checked.setToolTip("A translation is never sent without this tick; Quran text is never "
                                      "translated by a machine.")
        self.track_checked.toggled.connect(lambda _on: self._changed())
        column.addWidget(self.track_checked)
        return box

    def _browse_track(self) -> None:
        path, _kind = QFileDialog.getOpenFileName(self, "Translated caption file", "", "Captions (*.srt *.vtt)")
        if path:
            self.track_edit.setText(path)

    def link_values(self) -> dict:
        """The composer's link choices as linking.OPTIONS."""
        localized = {code: {"title": self.local_titles[code].text().strip(),
                            "description": self.local_descriptions[code].toPlainText().strip()}
                     for code in self.local_titles}
        tracks = []
        if self.track_edit.text().strip():
            tracks.append({"path": self.track_edit.text().strip(),
                           "language": str(self.track_language.currentData() or ""),
                           "checked": self.track_checked.isChecked()})
        elif self.track_checked.isChecked() and self.track_language.currentData():
            # No file: the tick sends the timeline's translated captions ("Captions (English)") as their own track.
            tracks.append({"path": "", "language": str(self.track_language.currentData()), "checked": True})
        return {"series": self.series_edit.text().strip(), "part": self.part_spin.value(),
                "playlist": self.playlist_tick.isChecked(), "language": str(self.language_combo.currentData() or ""),
                "localizations": {code: texts for code, texts in localized.items()
                                  if texts["title"] or texts["description"]},
                "captions": self.captions_tick.isChecked(), "tracks": tracks,
                "update_linked": self.update_tick.isChecked()}

    def load_links(self) -> None:
        """Show the open video's link choices and what it is linked to."""
        reader = getattr(self.releases, "links", None)
        if reader is None:
            return
        try:
            found = reader()
        except (ValueError, OSError) as error:
            self.links_note.setText(f"{LINKS_HINT} ({error})")
            return
        options = found.get("options") or {}
        self.series_edit.setText(str(options.get("series") or ""))
        self.part_spin.setValue(int(options.get("part") or 0))
        self.playlist_tick.setChecked(bool(options.get("playlist")))
        self.language_combo.setCurrentIndex(max(0, self.language_combo.findData(options.get("language") or "")))
        self.captions_tick.setChecked(bool(options.get("captions")))
        self.update_tick.setChecked(bool(options.get("update_linked", True)))
        localized = options.get("localizations") or {}
        for code, line in self.local_titles.items():
            line.setText(str((localized.get(code) or {}).get("title") or ""))
            self.local_descriptions[code].setPlainText(str((localized.get(code) or {}).get("description") or ""))
        track = (options.get("tracks") or [{}])[0]
        self.track_edit.setText(str(track.get("path") or ""))
        self.track_language.setCurrentIndex(max(0, self.track_language.findData(track.get("language") or "")))
        self.track_checked.setChecked(bool(track.get("checked")))
        self.links_note.setText(f"{found.get('words', '')} {LINKS_HINT}".strip())

    def save_links(self) -> bool:
        writer = getattr(self.releases, "set_links", None)
        if writer is None:
            return True
        try:
            writer(self.link_values())
        except (ValueError, OSError) as error:
            self.panel._say(str(error))
            return False
        return True

    def _build_approval(self) -> QWidget:
        """Steps 3 to 5, shown once the video is ready: the texts, the checks, the one approval."""
        self.approval_box = QWidget()
        column = QVBoxLayout(self.approval_box)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(ui_kit.SPACE[0])
        column.addWidget(_step(3, "Texts"))
        top = QHBoxLayout()
        self.video_label = _hint("")
        self.play_button = QPushButton("Play")
        self.play_button.setToolTip("Opens the finished video in your video player.")
        self.play_button.clicked.connect(self.play)
        top.addWidget(self.video_label, 1)
        top.addWidget(self.play_button)
        column.addLayout(top)
        self.source_label = _hint("")
        column.addWidget(self.source_label)
        self.rows_widget = QWidget()
        self.rows_layout = QVBoxLayout(self.rows_widget)
        self.rows_layout.setContentsMargins(0, 0, 0, 0)
        self.rows_layout.setSpacing(ui_kit.SPACE[0])
        column.addWidget(self.rows_widget)
        self.thumbnail_box = ThumbnailBox(self)   # Three thumbnails from the video's frames (Test & Compare).
        column.addWidget(self.thumbnail_box)
        column.addWidget(_step(4, "Checks"))
        self.checks_note = _hint("")
        self.checks_note.setAccessibleName("Checks summary")
        column.addWidget(self.checks_note)
        self.checks_widget = QWidget()
        self.checks_layout = QVBoxLayout(self.checks_widget)
        self.checks_layout.setContentsMargins(0, 0, 0, 0)
        self.checks_layout.setSpacing(ui_kit.SPACE[0])
        column.addWidget(self.checks_widget)
        column.addWidget(_step(5, "Approve"))
        self.audit_label = _hint("")
        self.audit_label.setAccessibleName("Export audit")
        column.addWidget(self.audit_label)
        buttons = QHBoxLayout()
        self.approve_button = QPushButton("Approve and publish")
        self.approve_button.setProperty("primary", True)
        self.approve_button.setToolTip("Your one approval: after it Cutroom publishes or schedules without asking "
                                       "again.")
        self.approve_button.clicked.connect(lambda: self.approve())
        self.drop_button = QPushButton("Cancel this plan")
        self.drop_button.setToolTip("Drops the exported video's plan; nothing is uploaded.")
        self.drop_button.clicked.connect(self.cancel_plan)
        buttons.addWidget(self.approve_button)
        buttons.addWidget(self.drop_button)
        column.addLayout(buttons)
        self.approval_box.setVisible(False)
        return self.approval_box

    def _build_queue(self) -> QGroupBox:
        box = QGroupBox("Publish queue")
        column = QVBoxLayout(box)
        column.setContentsMargins(6, 4, 6, 4)
        self.queue_list = QListWidget()
        self.queue_list.setAccessibleName("Publish queue")
        self.queue_list.setMinimumHeight(60)
        self.queue_list.currentItemChanged.connect(lambda *_args: self.update_buttons())
        column.addWidget(self.queue_list)
        self.queue_note = _hint("Approved videos wait here. A scheduled one is sent by this PC at its time, while "
                                "the PC and Cutroom are on.")
        column.addWidget(self.queue_note)
        buttons = QHBoxLayout()
        self.retry_button = QPushButton("Retry")
        self.retry_button.setToolTip("Tries the chosen failed item again.")
        self.retry_button.clicked.connect(self.retry)
        self.cancel_item_button = QPushButton("Cancel")
        self.cancel_item_button.setToolTip("Takes the chosen item out of the queue before it runs.")
        self.cancel_item_button.clicked.connect(self.cancel_item)
        buttons.addWidget(self.retry_button)
        buttons.addWidget(self.cancel_item_button)
        column.addLayout(buttons)
        return box

    # -- the steps' states ------------------------------------------------------------------------
    def step_states(self) -> dict[str, str]:
        """Each step's state from what is chosen, saved, ready, checked and approved."""
        intent = self._intent()
        ready = bool(self.release_id) and self.approval_box.isVisibleTo(self)
        states = {name: "waiting" for name in STEPS}
        if self.approved and not ready:
            return {name: "done" for name in STEPS}
        if not intent:
            states["Intent"] = "now"
            return states
        states["Intent"] = "done"
        if not self.intent_saved:
            states["Platforms"] = "now"
            return states
        states["Platforms"] = "done"
        if not ready:
            states["Texts"] = "now"
            return states
        states["Texts"] = "done"
        open_findings = blocked = False
        for row in self.rows.values():
            for finding_id, tick in row["accepts"].items():
                if not tick.isChecked():
                    open_findings = True
            if row["blocked"]:
                blocked = True
        if blocked:
            states["Checks"] = "blocked"
            return states
        if open_findings:
            states["Checks"] = "now"
            return states
        states["Checks"] = "done"
        states["Approve"] = "now"
        return states

    def update_steps(self) -> None:
        states = self.step_states()
        self.strip.set_states([states[name] for name in STEPS])
        now = next((name for name in STEPS if states[name] == "now"), "")
        blocked = next((name for name in STEPS if states[name] == "blocked"), "")
        if blocked:
            words = "A finding cannot be overridden: fix it and get the video ready again."
        elif now:
            words = NEXT_WORDS[now]
        elif all(state == "done" for state in states.values()):
            words = "Approved: the queue below does the rest."
        else:
            words = ""
        self.next_note.setText(words)
        self.next_note.setVisible(bool(words))

    def _changed(self) -> None:
        """A choice changed after it was saved: Save (or Get it ready) keeps it again."""
        self.intent_saved = False
        self.approved = False
        self.update_steps()

    # -- the intent -------------------------------------------------------------------------------
    def _intent(self) -> str:
        return next((ident for ident, button in self.intent_buttons.items() if button.isChecked()), "")

    def _intent_changed(self) -> None:
        self.when.setEnabled(self._intent() == "schedule")
        self.intent_saved = False
        self.update_buttons()
        self.update_steps()

    def load_intent(self) -> None:
        """Show the choice kept for the open video, or ask for it."""
        try:
            chosen = self.releases.intent()
        except (ValueError, OSError) as error:
            self.panel._say(str(error))
            chosen = None
        for button in self.intent_buttons.values():
            button.setAutoExclusive(False)
            button.setChecked(False)
            button.setAutoExclusive(True)
        if chosen is None:
            self.intent_note.setText("What happens with this video when it is finished? Not chosen yet: choose "
                                     "below and press Save.")
            self.privacy_combo.setCurrentIndex(0)      # Private, and the AI-made label automatic, by default.
            self.ai_combo.setCurrentIndex(0)
        else:
            self.intent_buttons[chosen["intent"]].setChecked(True)
            for ident, tick in self.platform_boxes.items():
                tick.setChecked(ident in chosen.get("platforms", []))
            if chosen.get("schedule"):
                moment = QDateTime.fromString(chosen["schedule"][:19], "yyyy-MM-ddTHH:mm:ss")
                if moment.isValid():
                    self.when.setDateTime(moment)
            for combo, key, default in ((self.privacy_combo, "privacy", "private"),
                                        (self.ai_combo, "ai_media", "auto")):
                combo.setCurrentIndex(max(0, combo.findData(chosen.get(key) or default)))
            names = ", ".join(PLATFORM_TITLES[ident].split(" (")[0] for ident in chosen.get("platforms", [])
                              if ident in PLATFORM_TITLES)
            when = f" at {chosen['schedule'][:16].replace('T', ' ')}" if chosen.get("schedule") else ""
            self.intent_note.setText(f"Chosen for this video: {INTENT_TITLES[chosen['intent']]}"
                                     f"{f' - {names}' if names else ''}{when}.")
        self.load_links()
        self.intent_saved = chosen is not None
        self._intent_changed()
        self.intent_saved = chosen is not None
        self.update_steps()

    def schedule_text(self) -> str:
        return self.when.dateTime().toString("yyyy-MM-ddTHH:mm:00") if self._intent() == "schedule" else ""

    def save_intent(self) -> bool:
        intent = self._intent()
        if not intent:
            self.panel._say("Choose Export only, Publish when I approve, or Schedule for a time first.")
            return False
        chosen = [ident for ident, tick in self.platform_boxes.items() if tick.isChecked()]
        try:
            self.releases.set_intent(intent, chosen, self.schedule_text(),
                                     privacy=str(self.privacy_combo.currentData() or "private"),
                                     ai_media=str(self.ai_combo.currentData() or "auto"))
        except (ValueError, OSError) as error:
            self.panel._say(str(error))
            return False
        if not self.save_links():
            return False
        self.intent_note.setText("Chosen for this video. When it is finished, press Get it ready.")
        self.panel._say("Kept for this video.", host=False)
        self.intent_saved = True
        self.update_steps()
        return True

    # -- get ready --------------------------------------------------------------------------------
    def get_ready(self) -> None:
        """Save the choice, then the plan: the export, the texts (the video's AI mode or this PC), the checks."""
        if not self.save_intent():
            return
        try:
            release = self.releases.start()
            words = self.releases.texts_ready()
        except (ValueError, OSError) as error:
            self.panel._say(str(error))
            return
        self.release_id = release["id"]
        self.approved = False
        self.panel._say(words, host=False)

        def work(progress, cancel):
            return self.releases.make_ready(release["id"], progress, cancel)

        def done(_result):
            self.show_approval(release["id"])
            self.panel.refresh_queue()
            self.panel._say("Ready: check the video and its texts, then approve once.")

        def failed(text):
            self.refresh()
            self.panel._say(text)
        self.panel._run_long("Getting the video ready", work, done, failed)

    # -- the approval -----------------------------------------------------------------------------
    def show_approval(self, release_id: str) -> None:
        try:
            view = self.releases.approval(release_id)
        except (ValueError, OSError) as error:
            self.panel._say(str(error))
            return
        self.release_id = release_id
        self.approved = False
        for row in self.rows.values():
            for key in ("box", "checks_box"):
                row[key].setParent(None)
                row[key].deleteLater()
        self.rows, self.shown = {}, {}
        video = str(view.get("video") or "")
        self.video_label.setText(f"The finished video: {Path(video).name if video else 'not exported'} "
                                 f"({_clock(view.get('duration_ms'))}). {view.get('intent_words', '')}")
        self.video_label.setToolTip(video)
        self.play_button.setEnabled(bool(video) and Path(video).is_file())
        self.source_label.setText(str(view.get("texts_source") or ""))
        for row in view["rows"]:
            self._add_row(row)
        self.thumbnail_box.show_release(view["rows"])
        open_count = sum(len(row["findings"]) for row in self.rows.values())
        self.checks_note.setText("Nothing to fix: every check passed." if not open_count else
                                 f"{open_count} finding{'s' if open_count != 1 else ''} to look at; each says how "
                                 "to fix it, and Upload anyway accepts one where the platform allows it.")
        self.audit_label.setText(str(view.get("audit_words") or ""))
        self.approve_button.setText(str(view.get("button") or "Approve"))
        self.approval_box.setVisible(True)
        _fit(self.approval_box)
        self.update_buttons()
        self.update_steps()

    def _add_row(self, row: dict) -> None:
        ident = row["platform"]
        title_words = str(row.get("title_words") or ident)
        box = QGroupBox(title_words)
        grid = QVBoxLayout(box)
        grid.setContentsMargins(6, 4, 6, 4)
        grid.addWidget(_hint(str(row.get("when") or "")))
        for key in ("privacy_words", "ai_words"):
            if row.get(key):
                grid.addWidget(_hint(str(row[key])))
        title = QLineEdit(str(row.get("title") or ""))
        title.setAccessibleName(f"{ident} title")
        title.setPlaceholderText("Title")
        description = QPlainTextEdit(str(row.get("description") or ""))
        description.setAccessibleName(f"{ident} description")
        description.setPlaceholderText("Caption or description")
        description.setFixedHeight(72)
        hashtags = QLineEdit(" ".join(row.get("hashtags") or []))
        hashtags.setAccessibleName(f"{ident} hashtags")
        hashtags.setPlaceholderText("#hashtags")
        grid.addWidget(title)
        grid.addWidget(description)
        grid.addWidget(hashtags)
        self.rows_layout.addWidget(box)
        checks_box = QGroupBox(title_words)
        checks = QVBoxLayout(checks_box)
        checks.setContentsMargins(6, 4, 6, 4)
        accepts: dict[str, QCheckBox] = {}
        findings = list(row.get("findings") or [])
        blocked = False
        for finding in findings:
            label = _hint(f"{finding.get('message', '')} {finding.get('fix', '')}".strip())
            checks.addWidget(label)
            if finding.get("overridable", True) and finding.get("check") not in ("policy", "content_policy"):
                tick = QCheckBox("Upload anyway")
                tick.setAccessibleName(f"{ident} upload anyway: {finding.get('id', '')}")
                tick.toggled.connect(lambda _on: self.update_steps())
                checks.addWidget(tick)
                accepts[str(finding.get("id", ""))] = tick
            else:
                blocked = True
        if not findings:
            checks.addWidget(_hint("Every check passed."))
        for reminder in row.get("reminders") or []:   # A checklist line for YouTube Studio: never blocking.
            note = _hint(f"To do in YouTube Studio: {reminder}")
            note.setAccessibleName(f"{ident} reminder")
            checks.addWidget(note)
        self._add_originality(ident, row, checks, first=not self.rows)
        self.checks_layout.addWidget(checks_box)
        self.rows[ident] = {"box": box, "checks_box": checks_box, "title": title, "description": description,
                            "hashtags": hashtags, "accepts": accepts, "findings": findings, "blocked": blocked}
        self.shown[ident] = self._texts(ident)

    # -- the originality guard in the checks step (originality.py; never blocking unless strict is on) ----------
    def _add_originality(self, ident: str, row: dict, layout, *, first: bool) -> None:
        """The originality score with its reasons and what to add; under the first platform also who recorded
        each source and the strict-blocking tick (the answers count for every platform)."""
        if first:
            self.originality_packages = {}
        pub = getattr(self.releases, "pub", None)
        if pub is None or not hasattr(pub, "originality") or not row.get("package_id"):
            return
        self.originality_packages[ident] = row["package_id"]
        try:
            report = pub.originality(row["package_id"])
        except (ValueError, OSError):
            return
        if not report:
            return
        words = f"Originality: {report['score']} of 100 ({report['level']}). " + " ".join(report.get("reasons") or [])
        if report.get("add"):
            words += " To add: " + "; ".join(report["add"]) + "."
        if report.get("level") != "good" and not report.get("blocks", report.get("strict_blocking")):
            words += " This is a warning: it does not stop the approval."
        label = _hint(words)
        label.setAccessibleName(f"{ident} originality")
        layout.addWidget(label)
        lighter = report.get("lighter") or {}
        if lighter.get("used") and lighter.get("words"):     # When and why the lighter rule was used (R15 / 97).
            note = _hint(str(lighter["words"]))
            note.setAccessibleName(f"{ident} originality lighter rule")
            layout.addWidget(note)
        if not first:
            return
        for source in report.get("sources") or []:
            if not source.get("path"):
                continue
            combo = QComboBox()
            combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            combo.setMinimumContentsLength(8)
            combo.setAccessibleName(f"Who recorded {source.get('name', '')}")
            combo.setToolTip(f"Who recorded '{source.get('name', '')}'? Not set counts as another scholar's talk. "
                             "The answer is kept for this file in every project.")
            for text, value in OWNERSHIP_CHOICES:
                combo.addItem(f"{source.get('name', '')}: {text}", value)
            combo.setCurrentIndex(max(0, combo.findData(source.get("ownership", ""))))
            combo.currentIndexChanged.connect(
                lambda _index, box=combo, path=source["path"], name=source.get("name", ""):
                self._set_ownership(path, str(box.currentData() or ""), name))
            layout.addWidget(combo)
        strict = QCheckBox("Strict: stop at a warning")
        strict.setAccessibleName("Originality strict blocking")
        strict.setToolTip("Strict: an originality warning must be ticked Upload anyway before you can approve. "
                          "Off by default: the warnings never stop the approval. A video made mostly from your own "
                          "recordings is never stopped.")
        strict.setChecked(bool(report.get("strict_blocking")))
        strict.toggled.connect(self._set_strict)
        layout.addWidget(strict)

    def _recheck_originality(self) -> None:
        """The two originality checks again for every platform of the plan (quick), then the approval redrawn."""
        for package_id in dict(getattr(self, "originality_packages", {})).values():
            self.releases.pub.recheck_originality(package_id)
        if self.release_id:
            self.show_approval(self.release_id)

    def _set_ownership(self, path: str, ownership: str, name: str) -> None:
        try:
            self.releases.pub.set_source_ownership(path, ownership, name)
            self._recheck_originality()
        except (ValueError, OSError) as error:
            self.panel._say(str(error))

    def _set_strict(self, on: bool) -> None:
        try:
            self.releases.pub.set_originality_strict(on)
            self._recheck_originality()
        except (ValueError, OSError) as error:
            self.panel._say(str(error))

    def _texts(self, ident: str) -> dict:
        row = self.rows[ident]
        return {"title": row["title"].text().strip(), "description": row["description"].toPlainText().strip(),
                "hashtags": row["hashtags"].text().split()}

    def upload_anyway(self) -> dict:
        return {ident: [key for key, tick in row["accepts"].items() if tick.isChecked()]
                for ident, row in self.rows.items()}

    def approve(self) -> bool:
        """The one approval: the edited texts are kept, then the plan is approved and its items go to the queue."""
        if not self.release_id:
            return False
        try:
            for ident in self.rows:
                texts = self._texts(ident)
                if texts != self.shown.get(ident):
                    self.releases.edit(self.release_id, ident, texts)
                    self.shown[ident] = texts
            release = self.releases.approve(self.release_id, self.upload_anyway())
        except (ValueError, OSError) as error:
            self.panel._say(str(error))
            return False
        self.approval_box.setVisible(False)
        self.release_id = ""
        self.approved = True
        waiting = sum(item["status"] == "waiting" for item in release.get("items", []))
        scheduled = sum(item["status"] == "scheduled" for item in release.get("items", []))
        words = "Approved. "
        words += f"{waiting} going now" if waiting else ""
        words += (", " if waiting and scheduled else "") + (f"{scheduled} scheduled on this PC" if scheduled else "")
        self.panel._say(words.strip().rstrip(".") + ".")
        self.refresh()
        self.tick()
        return True

    def cancel_plan(self) -> None:
        if not self.release_id:
            return
        try:
            self.releases.cancel(self.release_id)
        except (ValueError, OSError) as error:
            self.panel._say(str(error))
            return
        self.release_id = ""
        self.approval_box.setVisible(False)
        self.panel.refresh_queue()
        self.panel._say("The plan was cancelled; nothing was uploaded.")
        self.refresh()

    def play(self) -> None:
        video = self.video_label.toolTip()
        if video and Path(video).is_file():
            self.open_external(QUrl.fromLocalFile(video))

    # -- the queue --------------------------------------------------------------------------------
    def refresh(self) -> None:
        """The queue's lines, the plan of this video waiting for approval, the buttons, Windows kept awake."""
        try:
            items = self.releases.queue()
            current = self.releases.current()
        except (ValueError, OSError) as error:
            self.panel._say(str(error))
            items, current = [], None
        chosen = self._chosen()
        self.queue_list.clear()
        for item in items:
            line = QListWidgetItem(self.releases.item_words(item))
            line.setData(ROLE, (item["release_id"], item["platform"]))
            line.setData(ROLE + 1, item["status"])
            self.queue_list.addItem(line)
            if chosen == (item["release_id"], item["platform"]):
                self.queue_list.setCurrentItem(line)
        if current is not None and current.get("state") == "ready" and current["id"] != self.release_id:
            self.show_approval(current["id"])
        elif current is None or current.get("state") != "ready":
            self.approval_box.setVisible(False)
            self.release_id = ""
            if current is not None and current.get("state") == "approved":
                self.approved = True
        self._awake()
        self.update_buttons()
        self.update_steps()

    def _chosen(self):
        line = self.queue_list.currentItem()
        return tuple(line.data(ROLE)) if line is not None and line.data(ROLE) else None

    def _awake(self) -> None:
        if self.keep_awake is None:
            return
        try:
            wanted = self.queue_busy or self.releases.wants_awake()
        except (ValueError, OSError):
            wanted = self.queue_busy
        if wanted:
            self.keep_awake.hold()
        else:
            self.keep_awake.release()

    def tick(self) -> None:
        """Run the next due item (one at a time; never while the panel's own long job runs)."""
        if self.queue_busy or "long" in self.panel._busy:
            return
        try:
            due = self.releases.next_due()
        except (ValueError, OSError) as error:
            self.panel._say(str(error))
            return
        if due is None:
            self._awake()
            return
        release_id, platform = due
        self.queue_busy = True
        self._awake()

        def work(cancel, _progress):
            return self.releases.run_item(release_id, platform, None, cancel)

        def done(item):
            self.queue_busy = False
            self.panel._say(str((item or {}).get("notice") or "Done."))
            self.panel.refresh_queue()
            self.refresh()
            self.tick()   # The next due item, if any.

        def failed(text):
            self.queue_busy = False
            self.panel._say(text)
            self.refresh()
        self.panel._run("queue", "Publishing from the queue", work, done, failed, announce=False)

    def retry(self) -> None:
        chosen = self._chosen()
        if chosen is None:
            return
        try:
            self.releases.retry(*chosen)
        except (ValueError, OSError) as error:
            self.panel._say(str(error))
            return
        self.refresh()
        self.tick()

    def cancel_item(self) -> None:
        chosen = self._chosen()
        if chosen is None:
            return
        try:
            self.releases.cancel_item(*chosen)
        except (ValueError, OSError) as error:
            self.panel._say(str(error))
            return
        self.refresh()

    def update_buttons(self) -> None:
        busy = "long" in self.panel._busy
        self.ready_button.setEnabled(not busy and bool(self._intent()))
        self.save_button.setEnabled(bool(self._intent()))
        self.approve_button.setEnabled(not busy and bool(self.release_id))
        self.drop_button.setEnabled(not busy and bool(self.release_id))
        line = self.queue_list.currentItem()
        status = str(line.data(ROLE + 1)) if line is not None else ""
        self.retry_button.setEnabled(status in ("failed", "cancelled", "retry"))
        self.cancel_item_button.setEnabled(status in ("waiting", "scheduled", "retry"))

    def stop(self) -> None:
        """The panel closes: the timer stops and Windows may sleep again."""
        self.timer.stop()
        if self.keep_awake is not None:
            self.keep_awake.release()


class MetaSetupBox(QGroupBox):
    """Instagram and Facebook: waiting for the owner's Meta accounts; what he needs and how to make it."""

    def __init__(self, panel, parent=None):
        super().__init__("Instagram and Facebook", parent)
        self.panel = panel
        self.ticks: dict[str, QCheckBox] = {}
        column = QVBoxLayout(self)
        column.setContentsMargins(6, 4, 6, 4)
        self.state_label = _hint("")
        self.state_label.setAccessibleName("Meta accounts state")
        column.addWidget(self.state_label)
        self.steps = QVBoxLayout()
        column.addLayout(self.steps)
        buttons = QVBoxLayout()            # One under the other: both side by side pass 360 px.
        self.keys_button = QPushButton("Set up the app keys...")
        self.keys_button.setToolTip("The App ID and App secret of your own Meta developer app.")
        self.keys_button.clicked.connect(lambda: self.set_up_keys())
        self.open_button = QPushButton("Open Meta for Developers")
        self.open_button.setToolTip("Opens developers.facebook.com in your browser.")
        self.open_button.clicked.connect(self.open_developers)
        buttons.addWidget(self.keys_button)
        buttons.addWidget(self.open_button)
        column.addLayout(buttons)
        self.records: list[dict] = []

    def refresh(self, records: list[dict]) -> None:
        self.records = [record for record in records if record.get("manual")]
        self.setVisible(bool(self.records))
        if not self.records:
            return
        first = self.records[0]
        pending = str(first.get("pending") or "")
        self.state_label.setText(
            f"{pending}. Until they exist, Cutroom writes the 9:16 video and a caption file for you to post by "
            "hand. You need three things:" if pending else "Instagram and Facebook are switched on.")
        while self.steps.count():
            widget = self.steps.takeAt(0).widget()
            if widget is not None:
                widget.deleteLater()
        self.ticks = {}
        for index, step in enumerate(first.get("setup") or [], start=1):
            text = f"{index}. {SETUP_SHORT.get(step['id'], step['title'])}"
            tick = QCheckBox(text)
            tick.setChecked(bool(step.get("done")))
            tick.setAccessibleName(step["title"])
            tick.setToolTip(step["how"])
            tick.toggled.connect(lambda on, ident=step["id"]: self.set_done(ident, on))
            self.steps.addWidget(tick)
            self.steps.addWidget(_hint(f"{step['title']}: {step['how']}"))
            self.ticks[step["id"]] = tick
        _fit(self)

    def set_done(self, step: str, done: bool) -> None:
        values = dict(self.panel._setting("meta_setup", {}) or {})
        values[step] = bool(done)
        self.panel._store("meta_setup", values)

    def set_up_keys(self, client_id: str | None = None, client_secret: str | None = None) -> None:
        """One Meta app serves both: its App ID and secret are kept for Instagram and for Facebook."""
        if not self.records:
            return
        if client_id is None:
            from_panel = self.panel.app_keys_dialog(self.records[0])
            if from_panel is None:
                return
            client_id, client_secret = from_panel
        try:
            for record in self.records:
                self.panel.pub.set_client(str(record["id"]), str(client_id or ""), str(client_secret or ""))
        except (ValueError, OSError) as error:
            self.panel._say(str(error))
            return
        self.panel.refresh_platforms()
        self.panel._say("Saved the Meta app keys. The live upload still waits for your Meta accounts and Meta's "
                        "review.")

    def open_developers(self) -> None:
        url = str((self.records[0] if self.records else {}).get("developers_url") or "")
        if not url:
            return
        try:
            self.panel.api.open_url(url)
        except (ValueError, OSError) as error:
            self.panel._say(str(error))


# ----------------------------------------------------------------------------- the thumbnail step (Phase E rank 21)
THUMBNAIL_HINT = ("Three thumbnails from your own frames (A, B, C: a different frame, layout and background), with "
                  "the short title in your Brand Kit's font. Pick one, or upload all three to YouTube Studio's Test & "
                  "Compare, which shows each to viewers and keeps the one watched longest.")
LAYOUT_WORDS = {"subject_left": "the subject on the left", "subject_right": "the subject on the right",
                "title_centre": "the title in the middle"}
PREVIEW_WIDTH = 120


class ThumbnailBox(QGroupBox):
    """The composer's thumbnail step under the texts: the short title (the owner edits it), "No faces", Make three
    thumbnails (a job: thumbnail_composer through pub.make_thumbnails), the three variants with their readability
    check, Use this thumbnail, and "Upload all three for Test & Compare" (a checklist line for YouTube Studio)."""

    def __init__(self, release_box, parent=None):
        super().__init__("Thumbnail", parent)
        self.release_box = release_box
        self.package_id = ""           # The package the variants are made for (YouTube's when the plan has it).
        self.others: list[str] = []    # The plan's other packages (the same picture where their shape matches).
        self.variants: list[dict] = []
        column = QVBoxLayout(self)
        column.setContentsMargins(6, 4, 6, 4)
        column.setSpacing(ui_kit.SPACE[0])
        column.addWidget(_hint(THUMBNAIL_HINT))
        self.title_edit = QLineEdit()
        self.title_edit.setAccessibleName("Thumbnail title")
        self.title_edit.setPlaceholderText("Short title, at most five words")
        self.title_edit.setToolTip("The text on the thumbnails: a few words from the video's title. Urdu and Arabic "
                                   "are written right to left.")
        column.addWidget(self.title_edit)
        self.no_faces = QCheckBox("No faces (scenery and text only)")
        self.no_faces.setToolTip("Prefers frames without a face and leaves people out of the picture; good for "
                                 "recitation videos.")
        column.addWidget(self.no_faces)
        self.make_button = QPushButton("Make three thumbnails")
        self.make_button.setToolTip("Rates the video's frames (sharp, a face looking at the camera, no blink) and "
                                    "makes A, B and C beside the export. Nothing is generated.")
        self.make_button.clicked.connect(self.make)
        column.addWidget(self.make_button)
        self.group = QButtonGroup(self)
        self.choices: dict[str, dict] = {}
        for label in ("A", "B", "C"):
            row = QHBoxLayout()
            picture = QLabel()
            picture.setAccessibleName(f"Thumbnail {label} picture")
            picture.setFixedWidth(PREVIEW_WIDTH)
            button = QRadioButton(label)
            button.setAccessibleName(f"Thumbnail {label}")
            self.group.addButton(button)
            words = _hint("")
            words.setAccessibleName(f"Thumbnail {label} check")
            row.addWidget(picture)
            row.addWidget(button, 1)
            column.addLayout(row)
            column.addWidget(words)
            self.choices[label] = {"button": button, "picture": picture, "words": words}
        self.test_compare = QCheckBox("Upload all three to Test & Compare")
        self.test_compare.setToolTip("The chosen one goes up with the video; the approval lists a line to upload "
                                     "all three in YouTube Studio (the API cannot start a test).")
        column.addWidget(self.test_compare)
        self.use_button = QPushButton("Use this thumbnail")
        self.use_button.setToolTip("The chosen thumbnail goes up with the video.")
        self.use_button.clicked.connect(lambda: self.choose())
        self.folder_button = QPushButton("Open folder")
        self.folder_button.setToolTip("Opens the folder with the three thumbnails.")
        self.folder_button.clicked.connect(self.open_folder)
        column.addWidget(self.use_button)   # One under the other: the docked panel is 360 px wide.
        column.addWidget(self.folder_button)
        self.note = _hint("")
        self.note.setAccessibleName("Thumbnail note")
        column.addWidget(self.note)
        self.show_variants()

    @property
    def pub(self):
        return getattr(self.release_box.releases, "pub", None)

    def show_release(self, rows) -> None:
        """The approval's platform rows: the variants are made for YouTube's package (else the first)."""
        rows = [row for row in rows or [] if row.get("package_id")]
        source = next((row for row in rows if row.get("platform") == "youtube"), rows[0] if rows else None)
        self.package_id = str(source["package_id"]) if source else ""
        self.others = [str(row["package_id"]) for row in rows if row is not source]
        self.variants, chosen, test = [], "", False
        title = ""
        if source is not None and self.pub is not None:
            try:
                package = self.pub.store().get(self.package_id)
            except (ValueError, OSError):
                package = {}
            self.variants = [item for item in package.get("thumbnail_variants") or [] if isinstance(item, dict)]
            chosen = str(package.get("thumbnail_label") or "")
            test = bool(package.get("thumbnail_test"))
            title = str(package.get("thumbnail_title") or "")
            if not title:
                try:
                    import thumbnail_composer
                    title = thumbnail_composer.short_title(str(source.get("title") or ""))
                except ImportError:
                    title = str(source.get("title") or "")
        self.title_edit.setText(title)
        self.test_compare.setChecked(test)
        self.setEnabled(source is not None)
        self.show_variants(chosen)
        self.note.setText("")

    def show_variants(self, chosen: str = "") -> None:
        from PySide6.QtGui import QPixmap
        found = {item.get("label"): item for item in self.variants}
        for label, widgets in self.choices.items():
            item = found.get(label)
            widgets["button"].setEnabled(item is not None)
            widgets["button"].setChecked(item is not None and label == (chosen or "A"))
            if item is None:
                widgets["picture"].clear()
                widgets["words"].setText("")
                continue
            picture = QPixmap(str(item.get("path") or ""))
            if not picture.isNull():
                widgets["picture"].setPixmap(picture.scaledToWidth(PREVIEW_WIDTH,
                                                                   Qt.TransformationMode.SmoothTransformation))
            problems = [check["message"] for check in item.get("checks") or [] if not check.get("ok")]
            words = f"{label}: {LAYOUT_WORDS.get(item.get('layout'), item.get('layout', ''))}, the frame at " \
                    f"{_clock(item.get('ms'))}. {item.get('why', '')}"
            words += (" Check: " + " ".join(problems)) if problems else " Readable at the smallest size."
            widgets["words"].setText(words)
        ready = bool(self.variants)
        self.use_button.setEnabled(ready)
        self.test_compare.setEnabled(ready)
        self.folder_button.setEnabled(ready)

    def chosen_label(self) -> str:
        return next((label for label, widgets in self.choices.items() if widgets["button"].isChecked()), "")

    def make(self) -> None:
        """Make A, B and C in a job; the plan (title, kit, generated spans) is read here on the UI thread."""
        pub, panel = self.pub, self.release_box.panel
        if pub is None or not self.package_id:
            return
        try:
            plan = pub.thumbnail_plan(self.package_id, self.title_edit.text(), no_faces=self.no_faces.isChecked())
        except (ValueError, OSError) as error:
            panel._say(str(error))
            return

        def work(progress, cancel):
            return pub.make_thumbnails(plan, progress, cancel)

        def done(variants):
            self.variants = list(variants or [])
            self.show_variants()
            self.note.setText("Three thumbnails are ready: choose one, then Use this thumbnail.")
            panel._say("The three thumbnails are ready.", host=False)

        def failed(text):
            self.note.setText(text)
            panel._say(text)
        panel._run_long("Making the thumbnails", work, done, failed)

    def choose(self, label: str = "") -> bool:
        """The chosen variant goes up with the video (and with the plan's other packages of the same shape); with
        the Test & Compare tick the approval lists the YouTube Studio line."""
        pub = self.pub
        label = label or self.chosen_label()
        if pub is None or not label:
            return False
        try:
            package = pub.choose_thumbnail(self.package_id, label, test_compare=self.test_compare.isChecked(),
                                           others=self.others)
        except (ValueError, OSError) as error:
            self.release_box.panel._say(str(error))
            return False
        words = f"Thumbnail {label} goes up with the video."
        line = next((item["message"] for item in package.get("findings") or [] if item.get("reminder")
                     and item.get("check") == "thumbnail"), "")
        if line:
            words += f" To do in YouTube Studio: {line}"
        self.note.setText(words)
        return True

    def open_folder(self) -> None:
        if self.variants:
            folder = Path(str(self.variants[0].get("path") or "")).parent
            if folder.is_dir():
                self.release_box.open_external(QUrl.fromLocalFile(str(folder)))


__all__ = ["MetaSetupBox", "NEXT_WORDS", "PLATFORM_TITLES", "ReleaseBox", "STEPS", "ThumbnailBox"]
