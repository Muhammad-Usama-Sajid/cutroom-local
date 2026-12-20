"""The Publishing panel (PySide6): the docked panel of the extension (docs/PUBLISHING.md section 6).

Top to bottom, in a column that scrolls and stays usable at 360 px wide: Accounts (per platform: its accounts, Sign
in, Sign out, and "Set up the app keys..." until the owner's own app registration is entered); the package form
(platform, channel, export target, title, description with Insert chapters and Insert credits, tags, privacy,
schedule, Write with the model); the thumbnail picker (the frame at the playhead, three suggested frames as small
pictures, or a picture file); Check (each finding with its fix, and an "Upload anyway" box for each one the owner
may accept - never for the content policy); Export and Publish; the queue (every package with its state, Retry,
Open on the platform, Open the folder, Remove). Under the column: the working line (progress and Cancel) and the
status line.

Everything slow (signing in and out, the model, the frames, the check, the export and the upload) runs through
``api.run_job`` on a worker thread; only the finished result touches the widgets, on the UI thread. The logic is
the ``pub`` object (publishing.py) built on the same api; the panel takes it in its constructor and never imports
it. Every refusal (``pub.PublishError``, a ValueError) is shown as its sentence in the status line and through
``api.show_status``, never as a traceback. Nothing is sent before the owner presses Export and Publish; the first
publish to a platform shows the platform's limits and the private-only rule once (a flag in ``api.settings``).
"""

from __future__ import annotations

import datetime
import importlib.util
import inspect
import json
from pathlib import Path
import re
import sys
import threading

from PySide6.QtCore import QDateTime, QObject, QSize, Qt, QTime, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QFont, QIcon, QPixmap, QTextCursor
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QDateTimeEdit, QDialog, QDialogButtonBox,
                               QFileDialog, QFormLayout, QFrame, QGridLayout, QGroupBox, QHBoxLayout, QLabel,
                               QLayout, QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPlainTextEdit,
                               QProgressBar, QPushButton, QScrollArea, QToolButton, QVBoxLayout, QWidget)

PRIVACY = (("Private", "private"), ("Unlisted", "unlisted"), ("Public", "public"))
POLICY_CHECKS = frozenset({"policy", "content_policy"})
REUSE_STATES = frozenset({"draft", "checked", "exported", "failed"})   # The form unchanged: the same package again.
REPLACE_STATES = frozenset({"draft", "checked"})   # The form changed: the panel's own unsent draft is replaced.
STATE_WORDS = {"draft": "draft", "checked": "checked", "exported": "exported, not uploaded yet",
               "written": "written for you to post by hand",
               "uploading": "uploading", "uploaded": "uploaded", "failed": "failed"}
APPROVALS = {"youtube": "the YouTube Data API verification", "tiktok": "the TikTok app audit"}
REGISTRATIONS = {"youtube": "your own OAuth client in the Google Cloud Console (the type \"Desktop app\")",
                 "tiktok": "your own app on TikTok for Developers (Login Kit and the Content Posting API)"}
FRAME_ICON = QSize(60, 34)
PICTURE_ID = 4                 # The thumbnail group's ids: 0 the playhead, 1 to 3 the suggested frames, 4 a file.
SUGGESTED = 3
ID_ROLE = Qt.ItemDataRole.UserRole
NOTICE_KEY = "first_publish_notice_{}"
PICTURE_FILTER = "Pictures (*.png *.jpg *.jpeg *.webp);;All files (*)"
FOLDER_NOTE = "Writes the video, the metadata and the thumbnail to a folder, so you can post it by hand."
CHECK_HINT = "Check shows what the platform would refuse and how to fix it."
PARAGRAPH = "\u2029"            # How a selection of a text box writes a line break.
REFERENCE_CHAR = 6             # Segoe UI 9 pt: "Open on the platform" is 115 px wide.


def _sibling(name: str):
    """A sibling file of the package (the release panel), loaded as the extension's loader does."""
    full = f"cutroom_extension_publishing.{name}"
    path = Path(__file__).resolve().parent / f"{name}.py"
    module = sys.modules.get(full)
    if module is not None and getattr(module, "__file__", "") == str(path):
        return module
    spec = importlib.util.spec_from_file_location(full, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[full] = module
    spec.loader.exec_module(module)
    return module


def _hint(text: str) -> QLabel:
    label = QLabel(text)
    label.setWordWrap(True)
    label.setProperty("role", "caption")
    return label


def _sentence(text) -> str:
    """A message as one sentence: trimmed, ending with a full stop."""
    text = str(text or "").strip()
    if text and text[-1] not in ".!?":
        text += "."
    return text


def _clock(ms) -> str:
    """A time on the timeline as the platforms write it: 0:05, 2:10, 1:02:03."""
    seconds = max(0, int(ms or 0) // 1000)
    hours, rest = divmod(seconds, 3600)
    minutes, seconds = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes}:{seconds:02d}"


def parse_tags(text: str) -> list[str]:
    """The tags of a comma list: trimmed, empty ones dropped, each kept once (the first spelling wins)."""
    tags, seen = [], set()
    for part in str(text or "").replace("\n", ",").split(","):
        tag = part.strip()
        if tag and tag.lower() not in seen:
            seen.add(tag.lower())
            tags.append(tag)
    return tags


def is_online(platform: dict) -> bool:
    """A platform the owner signs in to (YouTube, TikTok); the folder package needs no account."""
    return str(platform.get("id", "")) != "folder" and platform.get("needs_sign_in", True) is not False


def can_override(finding: dict) -> bool:
    """Whether the owner may tick "Upload anyway" for a finding: never for the content policy."""
    return bool(finding.get("overridable")) and str(finding.get("check", "")) not in POLICY_CHECKS


def limit_lines(limits) -> list[str]:
    """The platform's limits as plain lines: a ``summary`` entry alone, else one line per entry."""
    if not isinstance(limits, dict) or not limits:
        return []
    if str(limits.get("summary", "") or "").strip():
        return [_sentence(limits["summary"])]
    return [_sentence(f"{str(key).replace('_', ' ').capitalize()}: {value}") for key, value in limits.items()]


def notice_text(platform: dict) -> str:
    """What the first publish to a platform says once: its limits and, until the app is approved, the rule that
    every upload is private."""
    title = str(platform.get("title", "") or platform.get("id", "the platform"))
    parts = [f"Before your first publish to {title}:"]
    lines = limit_lines(platform.get("limits"))
    if lines:
        parts.append(f"{title}'s limits:\n" + "\n".join(f"- {line}" for line in lines))
    if platform.get("private_only", True):
        approval = APPROVALS.get(str(platform.get("id", "")), "the platform's review of your app")
        parts.append(f"Until {approval} is done, {title} keeps every upload private: only you can see it, and you "
                     f"can make it public on {title} itself. The Folder platform writes the same package to a "
                     "folder, so you can also post it by hand.")
    parts.append("Nothing is sent before you press Continue.")
    return "\n\n".join(parts)


def call_with_optional(function, *args, **optional):
    """``function(*args)`` with each of ``optional`` that its signature accepts (all of them when it takes
    ``**kwargs``): the panel offers progress and cancel to calls that may or may not take them."""
    try:
        parameters = inspect.signature(function).parameters
    except (TypeError, ValueError):
        return function(*args)
    if any(parameter.kind == parameter.VAR_KEYWORD for parameter in parameters.values()):
        return function(*args, **optional)
    return function(*args, **{name: value for name, value in optional.items() if name in parameters})


class CancelFlag(threading.Event):
    """Set when the owner presses Cancel; reads the app's own cancel event of the job too (the app sets that one
    when it closes), so the logic has one event to look at."""

    def __init__(self):
        super().__init__()
        self.job_event = None

    def is_set(self) -> bool:
        job_event = self.job_event
        return super().is_set() or bool(job_event is not None and job_event.is_set())

    isSet = is_set


class _ProgressBridge(QObject):
    """Carries progress from the worker thread to the UI thread (a queued signal across threads)."""
    moved = Signal(object, object)   # (percent or None, text or None)


class _Column(QScrollArea):
    """The panel's scrolling column; its minimum width is its content's, so nothing is ever cut off at the side."""

    def minimumSizeHint(self) -> QSize:
        hint = super().minimumSizeHint()
        widget = self.widget()
        if widget is None:
            return hint
        extra = 2 * self.frameWidth() + self.verticalScrollBar().sizeHint().width()
        return QSize(widget.minimumSizeHint().width() + extra, hint.height())


def _narrow(combo: QComboBox) -> QComboBox:
    """A combo box whose minimum width does not follow its longest item (the panel docks at 360 px)."""
    combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    combo.setMinimumContentsLength(8)
    return combo


def _let_shrink(root: QWidget) -> None:
    """Each button, check box, combo box, date box and label under ``root`` asks no more width than its text needs
    in the app's own font (Segoe UI 9 pt, about REFERENCE_CHAR px a character), whatever font the platform falls
    back to: a layout never goes under its widgets' minimums, and the docked panel must fit 360 px."""
    def cap(widget, estimate: int) -> None:
        if widget.minimumWidth() == 0:
            widget.setMinimumWidth(min(widget.minimumSizeHint().width(), estimate))

    for button in root.findChildren(QToolButton):
        cap(button, max(FRAME_ICON.width(), len(button.text()) * REFERENCE_CHAR) + 12)
    for button in root.findChildren(QPushButton):
        cap(button, len(button.text()) * REFERENCE_CHAR + 18)
    for box in root.findChildren(QCheckBox):
        cap(box, len(box.text()) * REFERENCE_CHAR + 36)
    for combo in root.findChildren(QComboBox):
        cap(combo, combo.minimumContentsLength() * REFERENCE_CHAR + 30)
    for edit in root.findChildren(QDateTimeEdit):
        cap(edit, len(edit.displayFormat()) * REFERENCE_CHAR + 44)
    for label in root.findChildren(QLabel):
        words = re.sub(r"<[^>]+>", "", label.text()).split() if label.wordWrap() else [label.text()]
        cap(label, max((len(word) for word in words), default=0) * REFERENCE_CHAR + 4)
    # A layout keeps the minimums it measured (per widget, too) until it hears of a change, and a widget that was
    # never shown does not tell it: so it is told here.
    for layout in root.findChildren(QLayout):
        layout.invalidate()
    widget = root
    for child in root.findChildren(QWidget):
        child.updateGeometry()
    while widget is not None:
        widget.updateGeometry()
        widget = widget.parentWidget()


def _small_icon(path: str) -> QIcon:
    pixmap = QPixmap(path) if path else QPixmap()
    if pixmap.isNull():
        return QIcon()
    return QIcon(pixmap.scaled(FRAME_ICON, Qt.AspectRatioMode.KeepAspectRatio,
                               Qt.TransformationMode.SmoothTransformation))


# ----------------------------------------------------------------------------- dialogs
class AppKeysDialog(QDialog):
    """The client id (TikTok: client key) and secret of the owner's own app registration with a platform."""

    def __init__(self, platform: dict, parent=None):
        super().__init__(parent)
        ident = str(platform.get("id", ""))
        self.title = str(platform.get("title", "") or ident)
        labels = list(platform.get("client_labels") or [])
        self.id_label = "Client key" if ident == "tiktok" else (labels[0] if labels else "Client id")
        secret_label = labels[1] if len(labels) > 1 else "Client secret"
        self.setWindowTitle(f"App keys for {self.title}")
        layout = QVBoxLayout(self)
        where = (REGISTRATIONS.get(ident) or str(platform.get("registration", "") or "")
                 or f"your own app registration with {self.title}")
        self.note = _hint(f"These come from {where}: Cutroom ships without them, so uploads go through your own "
                          "app registration. They are kept on this PC, protected like the model keys.")
        layout.addWidget(self.note)
        form = QFormLayout()
        self.client_id = QLineEdit()
        self.client_id.setAccessibleName(f"{self.title} {self.id_label.lower()}")
        self.client_secret = QLineEdit()
        self.client_secret.setEchoMode(QLineEdit.EchoMode.Password)
        self.client_secret.setAccessibleName(f"{self.title} {secret_label.lower()}")
        form.addRow(self.id_label, self.client_id)
        form.addRow(secret_label, self.client_secret)
        layout.addLayout(form)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def values(self) -> tuple[str, str]:
        return self.client_id.text().strip(), self.client_secret.text().strip()


# ----------------------------------------------------------------------------- the panel
class PublishPanel(QWidget):
    """The panel; ``pub`` is the extension's publishing logic built on the same api (taken, never imported)."""

    def __init__(self, api, pub, parent=None):
        super().__init__(parent)
        self.api = api
        self.pub = pub
        self.platform_records: list[dict] = []
        self.account_rows: dict[str, dict] = {}      # platform id -> the widgets of its Accounts row
        self.packages: dict[str, dict] = {}          # package id -> the package as pub.packages() gave it
        self.package_id = ""                         # The package the form made last.
        self._package_key = ""                       # The form's values when it was made.
        self.findings: list[dict] = []
        self.findings_package = ""                   # The package the findings belong to.
        self.override_boxes: dict[str, QCheckBox] = {}
        self.frame_times: list[int] = []             # [the playhead, three suggested] once the frames are shown.
        self.picture_path = ""
        self.last_notice = ""
        self.open_external = QDesktopServices.openUrl   # Tests put a recorder here.
        self._cancel: CancelFlag | None = None
        self._busy: set[str] = set()
        self._shown_once = False
        self._bridge = _ProgressBridge(self)
        self._bridge.moved.connect(self._show_progress)
        self.setAccessibleName("Publish")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        self.content = QWidget()
        column = QVBoxLayout(self.content)
        column.setContentsMargins(2, 2, 2, 2)
        # The plan of this video with its one approval and the publish queue (release.py), when the logic has it.
        releases = getattr(pub, "releases", None)
        release_panel = _sibling("release_panel") if releases is not None else None
        self.release_box = release_panel.ReleaseBox(self, releases) if release_panel is not None else None
        if self.release_box is not None:
            column.addWidget(self.release_box)
        column.addWidget(self._build_accounts())
        self.meta_box = release_panel.MetaSetupBox(self) if release_panel is not None else None
        if self.meta_box is not None:
            column.addWidget(self.meta_box)
        column.addWidget(self._build_form())
        column.addWidget(self._build_thumbnail())
        column.addWidget(self._build_check())
        column.addWidget(self._build_queue())
        column.addStretch(1)
        self.scroll = _Column()
        self.scroll.setWidget(self.content)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        layout.addWidget(self.scroll, 1)

        self.working = QWidget()
        working = QHBoxLayout(self.working)
        working.setContentsMargins(0, 0, 0, 0)
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setAccessibleName("Publishing progress")
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.setToolTip("Stops the check, the export or the upload at its next step.")
        self.cancel_button.clicked.connect(self.cancel_job)
        working.addWidget(self.progress, 1)
        working.addWidget(self.cancel_button)
        self.working.setVisible(False)
        layout.addWidget(self.working)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        self.status.setAccessibleName("Publish status")
        layout.addWidget(self.status)
        _let_shrink(self)

        self.refresh_platforms()
        self._fill_targets()
        self.refresh_queue()
        self._update_buttons()
        if self.release_box is not None:
            self.release_box.load_intent()
            self.release_box.refresh()
            _let_shrink(self.release_box)

    # -- building ---------------------------------------------------------------------------------
    def _build_accounts(self) -> QGroupBox:
        box = QGroupBox("Accounts")
        self.accounts_layout = QVBoxLayout(box)
        self.accounts_layout.setContentsMargins(6, 4, 6, 4)
        self.accounts_note = _hint("Signing in opens the platform's own page in your browser; nothing is sent "
                                   "before you press Export and Publish.")
        self.accounts_layout.addWidget(self.accounts_note)
        return box

    def _build_form(self) -> QGroupBox:
        box = QGroupBox("Package")
        outer = QVBoxLayout(box)
        outer.setContentsMargins(6, 4, 6, 4)
        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.platform_combo = _narrow(QComboBox())
        self.platform_combo.setAccessibleName("Platform")
        self.platform_combo.currentIndexChanged.connect(self._platform_changed)
        form.addRow("Platform", self.platform_combo)
        self.platform_hint = _hint("")
        self.platform_hint.setVisible(False)
        form.addRow(self.platform_hint)
        self.channel_combo = _narrow(QComboBox())
        self.channel_combo.setAccessibleName("Channel")
        self.channel_combo.setToolTip("The YouTube channel or the TikTok account the video goes to.")
        form.addRow("Channel", self.channel_combo)
        self.target_combo = _narrow(QComboBox())
        self.target_combo.setAccessibleName("Export target")
        self.target_combo.setToolTip("Automatic picks by the sequence's shape: vertical for Shorts and TikTok, "
                                     "else 1080p or 4K.")
        form.addRow("Export target", self.target_combo)
        self.title_edit = QLineEdit()
        self.title_edit.setAccessibleName("Title")
        self.title_edit.setPlaceholderText("The project's name when left empty")
        form.addRow("Title", self.title_edit)
        self.description_edit = QPlainTextEdit()
        self.description_edit.setAccessibleName("Description")
        self.description_edit.setPlaceholderText("What the video is about. Chapters and credits can be inserted "
                                                 "with the buttons below.")
        self.description_edit.setMinimumHeight(80)
        self.description_edit.setMaximumHeight(160)
        form.addRow("Description", self.description_edit)
        inserts = QHBoxLayout()
        self.chapters_button = QPushButton("Insert chapters")
        self.chapters_button.setToolTip("The timeline's markers as chapter lines (\"0:00 Intro\"), at the cursor.")
        self.chapters_button.clicked.connect(self.insert_chapters)
        self.credits_button = QPushButton("Insert credits")
        self.credits_button.setToolTip("The credit lines the project's assets require, at the cursor.")
        self.credits_button.clicked.connect(self.insert_credits)
        inserts.addWidget(self.chapters_button)
        inserts.addWidget(self.credits_button)
        form.addRow("", inserts)
        self.tags_edit = QLineEdit()
        self.tags_edit.setAccessibleName("Tags")
        self.tags_edit.setPlaceholderText("Comma-separated, for example: travel, vlog")
        form.addRow("Tags", self.tags_edit)
        self.privacy_combo = _narrow(QComboBox())
        self.privacy_combo.setAccessibleName("Privacy")
        for title, value in PRIVACY:
            self.privacy_combo.addItem(title, value)
        self.privacy_combo.setToolTip("Who can see the upload; private by default. YouTube uses your choice (since 2 "
                                      "November 2026); TikTok keeps uploads private until its app audit passes.")
        form.addRow("Privacy", self.privacy_combo)
        schedule = QHBoxLayout()
        self.now_box = QCheckBox("Now")
        self.now_box.setChecked(True)
        self.now_box.setToolTip("Publish as soon as the upload is done; untick to choose a time.")
        self.schedule_edit = QDateTimeEdit()
        self.schedule_edit.setAccessibleName("Schedule")
        self.schedule_edit.setCalendarPopup(True)
        self.schedule_edit.setDisplayFormat("yyyy-MM-dd HH:mm")
        later = QDateTime.currentDateTime().addSecs(2 * 3600)
        later.setTime(QTime(later.time().hour(), 0))
        self.schedule_edit.setDateTime(later)
        self.schedule_edit.setEnabled(False)
        self.now_box.toggled.connect(lambda now: self.schedule_edit.setEnabled(not now))
        schedule.addWidget(self.now_box)
        schedule.addWidget(self.schedule_edit, 1)
        form.addRow("Schedule", schedule)
        outer.addLayout(form)
        self.write_button = QPushButton("Write with the model")
        self.write_button.setToolTip("Writes a title, a description and tags from the transcript with the model "
                                     "chosen for Publishing; edit them here before you publish.")
        self.write_button.clicked.connect(self.write_with_model)
        outer.addWidget(self.write_button)
        return box

    def _build_thumbnail(self) -> QGroupBox:
        box = QGroupBox("Thumbnail")
        outer = QVBoxLayout(box)
        outer.setContentsMargins(6, 4, 6, 4)
        frames = QHBoxLayout()
        frames.setSpacing(4)
        self.thumb_group = QButtonGroup(self)
        self.thumb_group.setExclusive(True)
        self.thumb_buttons: list[QToolButton] = []
        for index, text in enumerate(("Playhead", "1", "2", "3", "Picture")):
            button = QToolButton()
            button.setText(text)
            button.setCheckable(True)
            button.setIconSize(FRAME_ICON)
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
            button.setMinimumWidth(FRAME_ICON.width() + 8)   # The picture comes later; its room is kept now.
            button.setAccessibleName("Frame at the playhead" if index == 0 else
                                     "Picture file" if index == PICTURE_ID else f"Suggested frame {index}")
            self.thumb_group.addButton(button, index)
            self.thumb_buttons.append(button)
            if index != PICTURE_ID:
                frames.addWidget(button)
        frames.addStretch(1)
        self.thumb_buttons[0].setChecked(True)
        self.thumb_buttons[0].setToolTip("The frame at the playhead when you press Export and Publish.")
        for button in self.thumb_buttons[1:PICTURE_ID]:
            button.setToolTip("Press Show the frames to see the suggested frames.")
        outer.addLayout(frames)
        row = QHBoxLayout()
        self.frames_button = QPushButton("Show the frames")
        self.frames_button.setToolTip("Renders the frame at the playhead and three suggested frames.")
        self.frames_button.clicked.connect(lambda: self.load_frames())
        self.picture_button = QPushButton("Choose a picture...")
        self.picture_button.setToolTip("A picture file of your own as the thumbnail.")
        self.picture_button.clicked.connect(lambda: self.choose_picture())
        row.addWidget(self.frames_button)
        row.addWidget(self.picture_button)
        outer.addLayout(row)
        picture_row = QHBoxLayout()
        picture_row.addWidget(self.thumb_buttons[PICTURE_ID])
        self.picture_label = _hint("")
        picture_row.addWidget(self.picture_label, 1)
        self.thumb_buttons[PICTURE_ID].setVisible(False)
        outer.addLayout(picture_row)
        return box

    def _build_check(self) -> QGroupBox:
        box = QGroupBox("Check and publish")
        outer = QVBoxLayout(box)
        outer.setContentsMargins(6, 4, 6, 4)
        self.check_button = QPushButton("Check")
        self.check_button.setToolTip("Loudness, caption spelling, safe zones, black frames, missing files, the "
                                     "platform's limits and the music licences.")
        self.check_button.clicked.connect(self.check)
        outer.addWidget(self.check_button)
        self.findings_summary = _hint(CHECK_HINT)
        outer.addWidget(self.findings_summary)
        self.findings_box = QWidget()
        self.findings_layout = QVBoxLayout(self.findings_box)
        self.findings_layout.setContentsMargins(0, 0, 0, 0)
        self.findings_layout.setSpacing(4)
        outer.addWidget(self.findings_box)
        self.publish_button = QPushButton("Export and Publish")
        font = QFont(self.publish_button.font())
        font.setBold(True)
        self.publish_button.setFont(font)
        self.publish_button.setToolTip("One job: the export, the check and the upload, with progress and Cancel.")
        self.publish_button.clicked.connect(lambda: self.publish())
        outer.addWidget(self.publish_button)
        return box

    def _build_queue(self) -> QGroupBox:
        box = QGroupBox("Queue")
        outer = QVBoxLayout(box)
        outer.setContentsMargins(6, 4, 6, 4)
        self.queue_empty = _hint("No package yet.")
        outer.addWidget(self.queue_empty)
        self.queue = QListWidget()
        self.queue.setAccessibleName("Publishing queue")
        self.queue.setMinimumHeight(90)
        self.queue.setWordWrap(True)
        self.queue.currentItemChanged.connect(lambda _current, _previous: self._update_buttons())
        outer.addWidget(self.queue)
        buttons = QGridLayout()
        buttons.setSpacing(4)
        self.retry_button = QPushButton("Retry")
        self.retry_button.setToolTip("Starts a failed package again.")
        self.retry_button.clicked.connect(self.retry)
        self.remove_button = QPushButton("Remove")
        self.remove_button.setToolTip("Takes the package out of the queue; a video on the platform stays there.")
        self.remove_button.clicked.connect(self.remove_package)
        self.open_platform_button = QPushButton("Open on the platform")
        self.open_platform_button.clicked.connect(self.open_on_platform)
        self.open_folder_button = QPushButton("Open the folder")
        self.open_folder_button.clicked.connect(self.open_folder)
        buttons.addWidget(self.retry_button, 0, 0)
        buttons.addWidget(self.remove_button, 0, 1)
        buttons.addWidget(self.open_platform_button, 1, 0)
        buttons.addWidget(self.open_folder_button, 1, 1)
        outer.addLayout(buttons)
        return box

    # -- messages and jobs ------------------------------------------------------------------------
    def _say(self, text: str, host: bool = True) -> None:
        """One sentence in the status line and, unless ``host`` is False, in the window's status bar."""
        text = _sentence(text)
        self.status.setText(text)
        if host:
            try:
                self.api.show_status(text)
            except ValueError:
                pass

    def _run(self, name: str, label: str, work, done, failed=None, announce: bool = True) -> None:
        """``work(cancel, progress)`` on the host's worker thread; ``done(result)`` on the UI thread. ``name`` marks
        what is busy until the job ends (its buttons are off); a failure becomes one sentence, given to ``failed``
        when there is one, else shown in the status line."""
        self._busy.add(name)
        self._update_buttons()
        if announce:
            self._say(f"{label}...", host=False)

        def finished(result):
            self._busy.discard(name)
            self._update_buttons()
            done(result)

        def failure(message):
            self._busy.discard(name)
            self._update_buttons()
            message = str(message or "").strip()
            text = message if message.endswith((".", "!", "?")) else f"{label} failed: {message}"
            if failed is not None:
                failed(text)
            else:
                self._say(text)

        try:
            self.api.run_job(work, finished, failure, label=label)
        except ValueError as error:
            failure(str(error))

    def _run_long(self, label: str, call, done, failed=None, cancelled: str = "") -> None:
        """A job with the working line: ``call(progress, cancel)`` on the worker thread, where progress takes a
        percent, a sentence or both and cancel is the CancelFlag that Cancel sets. One such job at a time."""
        flag = CancelFlag()
        self._cancel = flag
        report = self.progress_callback()
        self.progress.setRange(0, 0)      # Busy until the first percent arrives.
        self.working.setVisible(True)

        def work(cancel, progress):
            flag.job_event = cancel
            return call(report, flag)

        def finish(result):
            self._end_working()
            done(result)

        def failure(text):
            pressed = flag.is_set()
            self._end_working()
            if pressed:
                self.refresh_queue()
                self._say(cancelled or "Cancelled.")
            elif failed is not None:
                failed(text)
            else:
                self._say(text)

        self._run("long", label, work, finish, failure)

    def _end_working(self) -> None:
        self._cancel = None
        self.working.setVisible(False)
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self._update_buttons()

    def progress_callback(self):
        """The progress the logic reports to, from any thread: ``progress(percent)``, ``progress(text)`` or
        ``progress(percent, text)``; a percent goes to the bar, a sentence to the status line."""
        bridge = self._bridge

        def progress(value=None, text=None):
            percent, words = None, None
            for part in (value, text):
                if isinstance(part, bool) or part is None:
                    continue
                if isinstance(part, (int, float)):
                    percent = max(0, min(100, int(part)))
                elif str(part).strip():
                    words = str(part).strip()
            try:
                bridge.moved.emit(percent, words)
            except RuntimeError:
                pass   # The panel is gone; the job ends on its own.
        return progress

    def _show_progress(self, percent, words) -> None:
        if percent is not None:
            if self.progress.maximum() == 0:
                self.progress.setRange(0, 100)
            self.progress.setValue(int(percent))
        if words:
            self._say(words, host=False)

    def cancel_job(self) -> None:
        """Cancel: the running check, export or upload stops at its next step."""
        if self._cancel is None or self._cancel.is_set():
            return
        self._cancel.set()
        self._say("Cancelling: the work stops at its next step.", host=False)
        self._update_buttons()

    def _update_buttons(self) -> None:
        long_busy = "long" in self._busy
        accounts_busy = "accounts" in self._busy
        for ident, row in self.account_rows.items():
            needs_client = bool((self._platform(ident) or {}).get("needs_client"))
            row["sign_in"].setEnabled(not accounts_busy and not needs_client)
            row["sign_out"].setEnabled(not accounts_busy and bool(row["combo"].currentData()))
            row["keys"].setEnabled(not accounts_busy)
        self.write_button.setEnabled("write" not in self._busy and not long_busy)
        self.frames_button.setEnabled("frames" not in self._busy)
        for index in range(1, PICTURE_ID):
            self.thumb_buttons[index].setEnabled(len(self.frame_times) > index)
        writing = "write" in self._busy   # The model's text is on its way: the package waits for it.
        self.check_button.setEnabled(not long_busy and not writing)
        self.publish_button.setEnabled(not long_busy and not writing)
        self.cancel_button.setEnabled(self._cancel is not None and not self._cancel.is_set())
        package = self.selected_package() or {}
        state = str(package.get("state", ""))
        self.retry_button.setEnabled(bool(package) and state == "failed" and not long_busy)
        self.remove_button.setEnabled(bool(package) and state != "uploading" and not long_busy)
        self.open_platform_button.setEnabled(bool(package.get("url")))
        self.open_folder_button.setEnabled(bool(package.get("folder")))
        if getattr(self, "release_box", None) is not None:
            self.release_box.update_buttons()

    def showEvent(self, event) -> None:
        """The first time the panel shows, the frames are rendered quietly for the thumbnail picker."""
        super().showEvent(event)
        if self.release_box is not None:   # The open video may have changed: its own choice and plan.
            self.release_box.load_intent()
            self.release_box.refresh()
        if not self._shown_once:
            self._shown_once = True
            self.load_frames(quiet=True)

    # -- settings ---------------------------------------------------------------------------------
    def _setting(self, key: str, default=None):
        settings = getattr(self.api, "settings", None)
        try:
            return settings.get(key, default) if settings is not None else default
        except (ValueError, OSError):
            return default

    def _store(self, key: str, value) -> None:
        settings = getattr(self.api, "settings", None)
        if settings is None:
            return
        try:
            if hasattr(settings, "set"):
                settings.set(key, value)
            else:
                settings[key] = value
        except (ValueError, OSError) as error:
            log = getattr(self.api, "log", None)
            if log is not None:
                log.warning("The publishing setting %s was not saved: %s", key, error)

    def _playhead(self) -> int:
        try:
            return int(getattr(self.api, "playhead_ms", 0) or 0)
        except (TypeError, ValueError):
            return 0

    # -- platforms and accounts -------------------------------------------------------------------
    def _platform(self, ident: str) -> dict | None:
        return next((record for record in self.platform_records if str(record.get("id", "")) == ident), None)

    def _title(self, ident: str) -> str:
        record = self._platform(ident) or {}
        return str(record.get("title", "") or ident)

    def refresh_platforms(self) -> None:
        """Read the platforms again: the Accounts rows, the platform list and the channels (the choices kept)."""
        try:
            self.platform_records = [dict(record) for record in (self.pub.platforms() or [])]
        except (ValueError, OSError) as error:
            self.platform_records = []
            self._say(str(error))
        self._fill_accounts()
        if getattr(self, "meta_box", None) is not None:
            self.meta_box.refresh(self.platform_records)
        chosen = self.platform_combo.currentData()
        self.platform_combo.blockSignals(True)
        self.platform_combo.clear()
        for record in self.platform_records:
            self.platform_combo.addItem(str(record.get("title", "") or record.get("id", "")), str(record.get("id")))
        index = self.platform_combo.findData(chosen) if chosen else -1
        self.platform_combo.setCurrentIndex(max(index, 0) if self.platform_records else -1)
        self.platform_combo.blockSignals(False)
        self._platform_changed()
        self._update_buttons()

    def set_approved(self, ident: str, approved: bool) -> None:
        """The platform approved the owner's app (or not any more): public uploads allowed or private only."""
        setter = getattr(self.pub, "set_approved", None)
        if not callable(setter):
            return
        try:
            setter(ident, bool(approved))
        except (ValueError, OSError) as error:
            self._say(str(error))
            return
        self.refresh_platforms()
        self._say(f"{self._title(ident)}: uploads may be public now." if approved
                  else f"{self._title(ident)}: every upload is private until you tick that the app is approved.")

    def _fill_accounts(self) -> None:
        """One row per platform the owner signs in to: its name and state, the accounts, Sign in, Sign out, and
        "Set up the app keys..." while the platform has no client id yet."""
        chosen = {ident: row["combo"].currentData() for ident, row in self.account_rows.items()}
        for row in self.account_rows.values():
            self.accounts_layout.removeWidget(row["widget"])
            row["widget"].deleteLater()
        self.account_rows = {}
        for record in self.platform_records:
            if not is_online(record):
                continue
            ident = str(record.get("id", ""))
            title = str(record.get("title", "") or ident)
            accounts = [account for account in record.get("accounts", []) or [] if isinstance(account, dict)]
            widget = QWidget()
            grid = QGridLayout(widget)
            grid.setContentsMargins(0, 2, 0, 2)
            grid.setHorizontalSpacing(4)
            name = QLabel(f"<b>{title}</b>")
            if record.get("needs_client"):
                state = "Needs your app keys first."
            elif accounts:
                state = f"Signed in: {len(accounts)} account{'s' if len(accounts) != 1 else ''}."
            else:
                state = "Not signed in."
            state_label = _hint(state)
            combo = _narrow(QComboBox())
            combo.setAccessibleName(f"{title} accounts")
            for account in accounts:
                combo.addItem(str(account.get("title", "") or account.get("id", "")), str(account.get("id", "")))
            if not accounts:
                combo.addItem("No account", "")
            index = combo.findData(chosen.get(ident)) if chosen.get(ident) else -1
            combo.setCurrentIndex(max(index, 0))
            combo.setEnabled(bool(accounts))
            sign_in = QPushButton("Sign in")
            sign_in.setAccessibleName(f"Sign in to {title}")
            sign_in.setToolTip("Set up the app keys first." if record.get("needs_client")
                               else f"Opens {title}'s sign-in page in your browser.")
            sign_in.clicked.connect(lambda _checked=False, ident=ident: self.sign_in(ident))
            sign_out = QPushButton("Sign out")
            sign_out.setAccessibleName(f"Sign out of {title}")
            sign_out.setToolTip("Signs out of the account chosen beside it and deletes its tokens on this PC.")
            sign_out.clicked.connect(lambda _checked=False, ident=ident: self.sign_out(ident))
            keys = QPushButton("Set up the app keys...")
            keys.setAccessibleName(f"Set up the {title} app keys")
            keys.setToolTip("The client id and secret of your own app registration.")
            keys.clicked.connect(lambda _checked=False, ident=ident: self.set_up_keys(ident))
            keys.setVisible(bool(record.get("needs_client")))
            approved = QCheckBox("My app is approved")
            approved.setAccessibleName(f"{title} app approved")
            approved.setToolTip(str(record.get("approval", "") or "Tick once the platform has approved your app: "
                                    "uploads may then be public. Until then every upload is private."))
            approved.setChecked(not record.get("private_only", True))
            approved.toggled.connect(lambda on, ident=ident: self.set_approved(ident, on))
            # YouTube no longer keeps an unverified app's uploads private (2 Nov 2026): no tick to set there.
            approved.setVisible(bool(record.get("needs_approval", True)))
            grid.addWidget(approved, 3, 0, 1, 3)
            grid.addWidget(name, 0, 0)
            grid.addWidget(state_label, 0, 1, 1, 2)
            grid.addWidget(combo, 1, 0)
            grid.addWidget(sign_in, 1, 1)
            grid.addWidget(sign_out, 1, 2)
            grid.addWidget(keys, 2, 0, 1, 3)
            grid.setColumnStretch(0, 1)
            combo.currentIndexChanged.connect(lambda _index: self._update_buttons())
            self.accounts_layout.addWidget(widget)
            self.account_rows[ident] = {"widget": widget, "state": state_label, "combo": combo, "sign_in": sign_in,
                                        "sign_out": sign_out, "keys": keys, "approved": approved}
            _let_shrink(widget)

    def _platform_changed(self, _index: int = -1) -> None:
        """The channel list follows the platform: its accounts, or a note that it needs none or a sign-in."""
        record = self._platform(str(self.platform_combo.currentData() or "")) or {}
        chosen = self.channel_combo.currentData()
        self.channel_combo.clear()
        accounts = [account for account in record.get("accounts", []) or [] if isinstance(account, dict)]
        if not record:
            self.channel_combo.addItem("No platform", "")
        elif not is_online(record):
            self.channel_combo.addItem("Not needed for this platform", "")
        elif not accounts:
            self.channel_combo.addItem("Not signed in: sign in under Accounts", "")
        for account in accounts:
            self.channel_combo.addItem(str(account.get("title", "") or account.get("id", "")),
                                       str(account.get("id", "")))
        index = self.channel_combo.findData(chosen) if chosen else -1
        self.channel_combo.setCurrentIndex(max(index, 0))
        self.channel_combo.setEnabled(bool(accounts))
        note = str(record.get("description", "") or "") or ("" if not record or is_online(record) else FOLDER_NOTE)
        self.platform_hint.setText(note)
        self.platform_hint.setVisible(bool(note))

    def _fill_targets(self) -> None:
        try:
            targets = [str(name) for name in (self.pub.targets() or [])]
        except (ValueError, OSError) as error:
            targets = []
            self._say(str(error))
        self.target_combo.clear()
        self.target_combo.addItem("Automatic (by the sequence's shape)", "")
        for name in targets:
            self.target_combo.addItem(name, name)

    def set_up_keys(self, platform_id: str, client_id: str | None = None, client_secret: str | None = None) -> None:
        """The app-keys dialog; ``client_id`` given skips it. The keys are saved through pub.set_client and the
        platform's Sign in comes on."""
        record = self._platform(platform_id) or {"id": platform_id, "title": platform_id}
        title = str(record.get("title", "") or platform_id)
        label = "client key" if platform_id == "tiktok" else "client id"
        if client_id is None:
            values = self.app_keys_dialog(record)
            if values is None:
                return
            client_id, client_secret = values
        client_id = str(client_id or "").strip()
        client_secret = str(client_secret or "").strip()
        if not client_id:
            self._say(f"Type the {label} of your {title} app registration first.")
            return
        try:
            self.pub.set_client(platform_id, client_id, client_secret)
        except (ValueError, OSError) as error:
            self._say(str(error))
            return
        self.refresh_platforms()
        self._say(f"Saved the app keys for {title}; you can sign in now.")

    def app_keys_dialog(self, record: dict) -> tuple[str, str] | None:
        """The app-keys dialog for a platform: (id, secret), None when cancelled."""
        dialog = AppKeysDialog(record, self)
        try:
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return None
            return dialog.values()
        finally:
            dialog.deleteLater()

    def sign_in(self, platform_id: str) -> None:
        """Sign in to a platform (a job: the platform's page opens in the browser and the panel waits for it)."""
        record = self._platform(platform_id) or {}
        title = self._title(platform_id)
        if record.get("needs_client"):
            self._say(f"Set up the app keys for {title} first: they come from your own app registration.")
            return
        pub = self.pub

        def work(cancel, progress):
            return pub.sign_in(platform_id)

        def done(account):
            account = account if isinstance(account, dict) else {}
            self.refresh_platforms()
            if str(self.platform_combo.currentData() or "") == platform_id and account.get("id"):
                index = self.channel_combo.findData(str(account["id"]))
                if index >= 0:
                    self.channel_combo.setCurrentIndex(index)
            name = str(account.get("title", "") or "")
            self._say(f"Signed in to {title} as {name}." if name else f"Signed in to {title}.")

        self._say(f"Opening {title}'s sign-in page in your browser: sign in there, then come back here.",
                  host=False)
        self._run("accounts", f"Signing in to {title}", work, done, announce=False)

    def sign_out(self, platform_id: str, account_id: str | None = None) -> None:
        """Sign out of an account (the one chosen in the platform's row when ``account_id`` is not given)."""
        row = self.account_rows.get(platform_id)
        title = self._title(platform_id)
        if account_id is None:
            account_id = str(row["combo"].currentData() or "") if row else ""
        if not account_id:
            self._say(f"There is no {title} account to sign out of.")
            return
        name = account_id
        if row is not None:
            index = row["combo"].findData(account_id)
            if index >= 0:
                name = row["combo"].itemText(index)
        pub = self.pub

        def work(cancel, progress):
            return pub.sign_out(platform_id, account_id)

        def done(_result):
            self.refresh_platforms()
            self._say(f"Signed out of {title} ({name}); its tokens on this PC are deleted.")

        self._run("accounts", f"Signing out of {title}", work, done)

    # -- the form ---------------------------------------------------------------------------------
    def schedule_value(self) -> str:
        """The schedule as ISO 8601 with this PC's UTC offset, or "" for now."""
        if self.now_box.isChecked():
            return ""
        moment = self.schedule_edit.dateTime().toPython()
        return moment.astimezone().isoformat(timespec="seconds")

    def thumbnail_choice(self) -> tuple[int | None, str]:
        """(thumbnail_ms, thumbnail_path): a frame time and no file, or no time and the picture file."""
        index = self.thumb_group.checkedId()
        if index == PICTURE_ID and self.picture_path:
            return None, self.picture_path
        if 1 <= index < PICTURE_ID and len(self.frame_times) > index:
            return int(self.frame_times[index]), ""
        return (int(self.frame_times[0]) if self.frame_times else self._playhead()), ""

    def form_values(self) -> tuple[str, dict]:
        """The platform id and the options pub.prepare takes, read from the form."""
        thumbnail_ms, thumbnail_path = self.thumbnail_choice()
        options = {"title": self.title_edit.text().strip(),
                   "description": self.description_edit.toPlainText().strip(),
                   "tags": parse_tags(self.tags_edit.text()),
                   "privacy": str(self.privacy_combo.currentData() or "private"),
                   "schedule": self.schedule_value(),
                   "target": str(self.target_combo.currentData() or ""),
                   "thumbnail_ms": thumbnail_ms,
                   "thumbnail_path": thumbnail_path,
                   "channel": str(self.channel_combo.currentData() or "")}
        return str(self.platform_combo.currentData() or ""), options

    def prepare_package(self) -> str:
        """The package of the form as it is now: the last one again while nothing changed, else a new one (the
        panel's own unsent draft of before is removed). "" with a sentence when the form cannot make one."""
        platform, options = self.form_values()
        if not platform:
            self._say("Choose a platform first.")
            return ""
        if options["schedule"]:
            moment = datetime.datetime.fromisoformat(options["schedule"])
            if moment <= datetime.datetime.now().astimezone():
                self._say("The schedule is in the past: choose a later time, or tick Now.")
                return ""
        key = json.dumps([platform, options], sort_keys=True, default=str)
        self.refresh_queue()
        current = self.packages.get(self.package_id) if self.package_id else None
        state = str((current or {}).get("state", ""))
        if current is not None and key == self._package_key and state in REUSE_STATES:
            refresh = getattr(self.pub, "refresh", None)
            if callable(refresh):
                # The same form, maybe a changed timeline (a corrected caption, a new marker): the package's facts
                # are read again before it is checked or published.
                try:
                    refresh(self.package_id)
                except (ValueError, OSError) as error:
                    self._say(str(error))
                    return ""
            return self.package_id
        try:
            package = self.pub.prepare(platform, options)
        except (ValueError, OSError) as error:
            self._say(str(error))
            return ""
        if current is not None and state in REPLACE_STATES:
            try:
                self.pub.remove(self.package_id)
            except (ValueError, OSError):
                pass   # The old draft stays in the queue; the owner can remove it there.
        self.package_id = str((package or {}).get("id", "") if isinstance(package, dict) else "")
        self._package_key = key if self.package_id else ""
        if not self.package_id:
            self._say("The package could not be made; nothing was sent.")
            return ""
        if self.findings_package and self.findings_package != self.package_id:
            self.show_findings([], "")
            self.findings_summary.setText("The form changed since the last check: Check again, or Export and "
                                          "Publish, which checks first.")
        self.refresh_queue()
        return self.package_id

    def _insert(self, read, empty: str, what: str) -> None:
        try:
            text = str(read() or "").strip()
        except (ValueError, OSError) as error:
            self._say(str(error))
            return
        if not text:
            self._say(empty)
            return
        cursor = self.description_edit.textCursor()
        before, after = self._around(cursor, QTextCursor.MoveOperation.Start), self._around(
            cursor, QTextCursor.MoveOperation.End)
        lead = "" if not before.strip() else "\n" * (2 - min(2, len(before) - len(before.rstrip("\n"))))
        trail = "" if not after.strip() else "\n" * (2 - min(2, len(after) - len(after.lstrip("\n"))))
        cursor.insertText(lead + text + trail)
        self.description_edit.setTextCursor(cursor)
        count = len([line for line in text.splitlines() if line.strip()])
        self._say(f"Inserted {count} {what} line{'s' if count != 1 else ''} into the description.", host=False)

    @staticmethod
    def _around(cursor: QTextCursor, towards) -> str:
        """The text between the cursor and the start or the end (an emoji counts as Qt counts it)."""
        probe = QTextCursor(cursor)
        probe.clearSelection()
        probe.movePosition(towards, QTextCursor.MoveMode.KeepAnchor)
        return probe.selectedText().replace(PARAGRAPH, "\n")

    def insert_chapters(self) -> None:
        """The chapter lines at the description's cursor; the status line then says where they come from and which
        markers were used or skipped and why (Publisher.chapters_note; question 110)."""
        note_of = getattr(self.pub, "chapters_note", None)
        try:
            note = str(note_of() or "").strip() if callable(note_of) else ""
        except (ValueError, OSError):
            note = ""
        empty = note or ("The sequence has no markers, so there are no chapters yet: add a marker where each part "
                         "starts.")
        before = self.description_edit.toPlainText()
        self._insert(self.pub.chapters_text, empty, "chapter")
        if note and self.description_edit.toPlainText() != before:
            self.status.setText(f"{self.status.text()}\n{note}")

    def insert_credits(self) -> None:
        """The credit lines the project's assets require, at the description's cursor."""
        self._insert(self.pub.credits_text, "No asset in this project needs a credit line.", "credit")

    def write_with_model(self) -> None:
        """The model writes a title, a description and tags from the transcript; they land in the form for
        editing (nothing is published)."""
        package_id = self.prepare_package()
        if not package_id:
            return
        pub = self.pub
        ready = getattr(pub, "model_ready", None)
        if callable(ready):
            # Here, on the UI thread: a model that leaves the PC asks the owner's consent through a dialog.
            try:
                ready()
            except (ValueError, OSError) as error:
                self._say(str(error))
                return

        def work(cancel, progress):
            return pub.write_with_model(package_id)

        def done(written):
            written = written if isinstance(written, dict) else {}
            filled = []
            if str(written.get("title", "") or "").strip():
                self.title_edit.setText(str(written["title"]).strip())
                filled.append("the title")
            if str(written.get("description", "") or "").strip():
                self.description_edit.setPlainText(str(written["description"]).strip())
                filled.append("the description")
            tags = written.get("tags")
            tags = parse_tags(tags) if isinstance(tags, str) else [str(tag) for tag in (tags or []) if str(tag)]
            if tags:
                self.tags_edit.setText(", ".join(tags))
                filled.append("the tags")
            if not filled:
                self._say("The model wrote nothing usable; the form is as it was.")
                return
            words = filled[0] if len(filled) == 1 else ", ".join(filled[:-1]) + " and " + filled[-1]
            self._say(f"The model wrote {words}: edit them here before you publish.")

        self._run("write", "Writing with the model", work, done)

    # -- the thumbnail ----------------------------------------------------------------------------
    def load_frames(self, quiet: bool = False) -> None:
        """Render the frame at the playhead and three suggested frames as small pictures (a job). ``quiet`` keeps a
        refusal out of the window's status bar (the first show of the panel)."""
        if "frames" in self._busy:
            return
        folder = Path(self.api.data_dir) / "frames"
        current = self._playhead()
        pub = self.pub

        def work(cancel, progress):
            folder.mkdir(parents=True, exist_ok=True)
            for old in folder.glob("frame-*.png"):
                try:
                    old.unlink()
                except OSError:
                    pass
            times = [current] + [int(ms) for ms in list(pub.suggested_frames() or [])[:SUGGESTED]]
            pictures, refusal = [], ""
            for ms in times:
                if cancel.is_set():
                    break
                try:
                    pictures.append(str(pub.frame(ms, folder / f"frame-{ms}.png") or ""))
                except ValueError as error:
                    pictures.append("")
                    refusal = refusal or str(error)
            return times, pictures, refusal

        def done(outcome):
            times, pictures, refusal = outcome
            self.frame_times = [int(ms) for ms in times]
            for index, button in enumerate(self.thumb_buttons[:PICTURE_ID]):
                button.setIcon(_small_icon(pictures[index] if index < len(pictures) else ""))
                if index < len(self.frame_times):
                    where = "at the playhead" if index == 0 else "suggested"
                    button.setToolTip(f"The frame {where}: {_clock(self.frame_times[index])}.")
            self._update_buttons()
            if not any(pictures):
                self._say(refusal or "No frame could be rendered.", host=not quiet)
                return
            count = len(self.frame_times) - 1
            self._say(f"Showing the frame at the playhead ({_clock(current)}) and {count} suggested "
                      f"frame{'s' if count != 1 else ''}: choose one for the thumbnail.", host=False)

        def failed(text):
            self._say(text, host=not quiet)

        self._run("frames", "Rendering the frames", work, done, failed, announce=not quiet)

    def choose_picture(self, path: str | None = None) -> None:
        """A picture file as the thumbnail; ``path`` given skips the file dialog."""
        if not path:
            path, _filter = QFileDialog.getOpenFileName(self, "Choose a thumbnail picture", "", PICTURE_FILTER)
        if not path:
            return
        if not Path(path).is_file():
            self._say(f"The picture {Path(path).name} is not there.")
            return
        self.picture_path = str(path)
        button = self.thumb_buttons[PICTURE_ID]
        button.setIcon(_small_icon(self.picture_path))
        button.setToolTip(self.picture_path)
        button.setVisible(True)
        button.setChecked(True)
        self.picture_label.setText(Path(path).name)
        self._say(f"The thumbnail is the picture {Path(path).name}.", host=False)

    # -- check and publish ------------------------------------------------------------------------
    def show_findings(self, findings: list, package_id: str) -> None:
        """The findings of a check: each with its fix, an "Upload anyway" box for those the owner may accept
        (never for the content policy), and a summary line."""
        while self.findings_layout.count():
            item = self.findings_layout.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        self.findings = [dict(finding) for finding in findings or [] if isinstance(finding, dict)]
        self.findings_package = package_id
        self.override_boxes = {}
        for finding in self.findings:
            frame = QFrame()
            frame.setFrameShape(QFrame.Shape.StyledPanel)
            box = QVBoxLayout(frame)
            box.setContentsMargins(6, 4, 6, 4)
            box.setSpacing(2)
            message = _sentence(finding.get("message", "") or finding.get("check", ""))
            if finding.get("ok"):
                box.addWidget(_hint(f"Passed: {message}"))
                self.findings_layout.addWidget(frame)
                continue
            at_ms = finding.get("at_ms")
            label = QLabel(f"At {_clock(at_ms)}: {message}" if isinstance(at_ms, (int, float)) else message)
            label.setWordWrap(True)
            box.addWidget(label)
            if str(finding.get("fix", "") or "").strip():
                box.addWidget(_hint(f"Fix: {_sentence(finding['fix'])}"))
            if can_override(finding):
                tick = QCheckBox("Upload anyway")
                tick.setAccessibleName(f"Upload anyway: {message}")
                tick.setToolTip("Publish with this finding as it is.")
                tick.toggled.connect(lambda _on: self._summarise())
                box.addWidget(tick)
                self.override_boxes[str(finding.get("id", ""))] = tick
            elif str(finding.get("check", "")) in POLICY_CHECKS:
                box.addWidget(_hint("The content policy's refusal cannot be overridden."))
            else:
                box.addWidget(_hint("This one cannot be overridden: fix it, then check again."))
            self.findings_layout.addWidget(frame)
        _let_shrink(self.findings_box)
        self._summarise()
        self.scroll.updateGeometry()

    def _summarise(self) -> None:
        if not self.findings_package:
            self.findings_summary.setText(CHECK_HINT)
            return
        blocking = self.blocking_findings()
        problems = [finding for finding in self.findings if not finding.get("ok")]
        if not problems:
            self.findings_summary.setText("Every check passed: the package can be published.")
        elif not blocking:
            self.findings_summary.setText("Every finding left is ticked Upload anyway: the package can be "
                                          "published.")
        else:
            count = len(blocking)
            self.findings_summary.setText(f"{count} finding{'s' if count != 1 else ''} to look at: fix "
                                          f"{'them' if count != 1 else 'it'} and press Check again, or tick "
                                          "Upload anyway where you accept one.")

    def upload_anyway_ids(self) -> list[str]:
        """The ids of the findings the owner ticked Upload anyway for."""
        return [ident for ident, tick in self.override_boxes.items() if tick.isChecked()]

    def blocking_findings(self) -> list[dict]:
        """The findings that stop the upload: every problem that is not ticked Upload anyway."""
        ticked = set(self.upload_anyway_ids())
        return [finding for finding in self.findings
                if not finding.get("ok") and str(finding.get("id", "")) not in ticked]

    def check(self) -> None:
        """Run the pre-publish checks on the form's package (a job with the working line)."""
        package_id = self.prepare_package()
        if not package_id:
            return
        pub = self.pub

        def call(progress, cancel):
            return call_with_optional(pub.check, package_id, progress=progress, cancel=cancel)

        def done(findings):
            self.show_findings(list(findings or []), package_id)
            self.refresh_queue()
            blocking = self.blocking_findings()
            if blocking:
                count = len(blocking)
                self._say(f"The check found {count} thing{'s' if count != 1 else ''} to look at; each has its "
                          "fix below.")
            else:
                self._say("Every check passed: the package can be published.")

        self._run_long("Checking the package", call, done, cancelled="Cancelled the check.")

    def notice_dialog(self, text: str) -> bool:
        """The first-publish notice as a question: Continue or Cancel."""
        box = QMessageBox(QMessageBox.Icon.Information, "Before the first publish", text,
                          QMessageBox.StandardButton.Cancel, self)
        go = box.addButton("Continue", QMessageBox.ButtonRole.AcceptRole)
        try:
            box.exec()
            return box.clickedButton() is go
        finally:
            box.deleteLater()

    def first_publish_notice(self, platform_id: str, answer: bool | None = None) -> bool:
        """The platform's limits and the private-only rule, once per platform (a flag in api.settings); ``answer``
        given skips the dialog. False when the owner stops there."""
        record = self._platform(platform_id)
        if record is None or not is_online(record):
            return True
        if not limit_lines(record.get("limits")) and not record.get("private_only", True):
            return True   # Nothing to say for this platform.
        key = NOTICE_KEY.format(platform_id)
        if self._setting(key):
            return True
        self.last_notice = notice_text(record)
        if answer is None:
            answer = self.notice_dialog(self.last_notice)
        if not answer:
            return False
        self._store(key, True)
        return True

    def publish(self, notice_answer: bool | None = None) -> None:
        """Export and Publish: one job that exports, checks and uploads the form's package, with progress and
        Cancel. Refused first while a finding of the last check is neither fixed nor ticked Upload anyway."""
        if "long" in self._busy or "write" in self._busy:
            return
        package_id = self.prepare_package()
        if not package_id:
            return
        platform_id = str(self.platform_combo.currentData() or "")
        title = self._title(platform_id)
        if self.findings_package == package_id:
            blocking = self.blocking_findings()
            if blocking:
                first = blocking[0]
                more = f" {len(blocking)} findings are still open." if len(blocking) > 1 else ""
                if can_override(first):
                    self._say(f"Not published: {_sentence(first.get('message', ''))} Fix it and press Check again, "
                              f"or tick Upload anyway for it.{more}")
                else:
                    self._say(f"Not published: {_sentence(first.get('message', ''))} This finding cannot be "
                              f"overridden: fix it, then check again.{more}")
                return
        if not self.first_publish_notice(platform_id, notice_answer):
            self._say(f"Not published; nothing was sent to {title}.")
            return
        upload_anyway = self.upload_anyway_ids() if self.findings_package == package_id else []
        pub = self.pub

        def call(progress, cancel):
            return pub.publish(package_id, upload_anyway=list(upload_anyway), progress=progress, cancel=cancel)

        def failed(text):
            self.refresh_queue(select=package_id)
            self._show_package_findings(package_id)
            self._say(text)

        self._run_long("Exporting and publishing", call, lambda result: self._published(package_id, result),
                       failed, cancelled="Cancelled: nothing more is sent. The package stays in the queue; Retry "
                                         "starts it again.")

    def _published(self, package_id: str, result) -> None:
        result = result if isinstance(result, dict) else {}
        self.refresh_queue(select=str(result.get("id", "") or package_id))
        package = self.packages.get(package_id, {})
        name = str(package.get("title", "") or self.title_edit.text().strip() or "the video")
        platform_id = str(package.get("platform", "") or self.platform_combo.currentData() or "")
        title = self._title(platform_id)
        url = str(result.get("url", "") or "")
        folder = str(result.get("folder", "") or "")
        privacy = str(result.get("privacy", "") or package.get("privacy", "") or "")
        if url:
            kind = f" as a {privacy} video" if privacy else ""
            extra = f" The upload package is in {folder}." if folder else ""
            self._say(f"Published '{name}' to {title}{kind}; Open on the platform shows it ({url}).{extra}")
        elif folder:
            self._say(f"Wrote the upload package of '{name}' to {folder}: the video, the metadata and the "
                      "thumbnail.")
        else:
            state = str(result.get("state", "") or "")
            self._say(f"'{name}' is {STATE_WORDS.get(state, state or 'in the queue')}.")

    def _show_package_findings(self, package_id: str) -> None:
        """After a refused publish: the package's latest findings (when the logic keeps them) with their boxes."""
        findings = (self.packages.get(package_id) or {}).get("findings")
        if isinstance(findings, list) and findings:
            ticked = set(self.upload_anyway_ids()) if self.findings_package == package_id else set()
            self.show_findings(findings, package_id)
            for ident, tick in self.override_boxes.items():
                tick.setChecked(ident in ticked)

    # -- the queue --------------------------------------------------------------------------------
    def refresh_queue(self, select: str = "") -> None:
        """Every package with its state; the chosen one stays chosen (or ``select``)."""
        chosen = select or self._selected_id()
        try:
            packages = [dict(package) for package in (self.pub.packages() or []) if isinstance(package, dict)]
        except (ValueError, OSError) as error:
            packages = []
            self._say(str(error))
        self.packages = {str(package.get("id", "")): package for package in packages}
        self.queue.blockSignals(True)
        self.queue.clear()
        for package in packages:
            ident = str(package.get("id", ""))
            state = str(package.get("state", "") or "draft")
            words = STATE_WORDS.get(state, state)
            if state == "uploaded" and package.get("privacy"):
                words = f"uploaded ({package['privacy']})"
            name = str(package.get("title", "") or "Untitled")
            item = QListWidgetItem(f"{name} - {self._title(str(package.get('platform', '')))}: {words}")
            item.setData(ID_ROLE, ident)
            tip = [f"State: {words}."]
            if package.get("error"):
                tip.append(_sentence(package["error"]))
            if package.get("url"):
                tip.append(str(package["url"]))
            if package.get("folder"):
                tip.append(str(package["folder"]))
            item.setToolTip("\n".join(tip))
            self.queue.addItem(item)
            if ident == chosen:
                self.queue.setCurrentItem(item)
        self.queue.blockSignals(False)
        self.queue_empty.setVisible(not packages)
        self._update_buttons()

    def _selected_id(self) -> str:
        item = self.queue.currentItem()
        return str(item.data(ID_ROLE) or "") if item is not None else ""

    def selected_package(self) -> dict | None:
        ident = self._selected_id()
        return self.packages.get(ident) if ident else None

    def select_package(self, package_id: str) -> None:
        for row in range(self.queue.count()):
            if self.queue.item(row).data(ID_ROLE) == package_id:
                self.queue.setCurrentRow(row)
                return

    def retry(self) -> None:
        """Start the chosen failed package again (a job with the working line)."""
        package = self.selected_package()
        if not package or str(package.get("state", "")) != "failed":
            self._say("Choose a failed package in the queue first.")
            return
        package_id = str(package.get("id", ""))
        pub = self.pub

        def call(progress, cancel):
            return call_with_optional(pub.retry, package_id, progress=progress, cancel=cancel)

        def done(result):
            if isinstance(result, dict) and (result.get("url") or result.get("folder")):
                self._published(package_id, result)
                return
            self.refresh_queue(select=package_id)
            state = str((self.packages.get(package_id) or {}).get("state", "") or "")
            self._say(f"Retried '{package.get('title', '') or 'the package'}': it is "
                      f"{STATE_WORDS.get(state, state or 'in the queue')}.")

        def failed(text):
            self.refresh_queue(select=package_id)
            self._say(text)

        self._run_long("Retrying the package", call, done, failed,
                       cancelled="Cancelled the retry: the package stays in the queue.")

    def remove_package(self) -> None:
        """Take the chosen package out of the queue (a video already on the platform stays there)."""
        package = self.selected_package()
        if not package:
            self._say("Choose a package in the queue first.")
            return
        if str(package.get("state", "")) == "uploading":
            self._say("The package is uploading: cancel it first.")
            return
        ident = str(package.get("id", ""))
        try:
            self.pub.remove(ident)
        except (ValueError, OSError) as error:
            self._say(str(error))
            return
        if ident == self.package_id:
            self.package_id, self._package_key = "", ""
        if ident == self.findings_package:
            self.show_findings([], "")
        self.refresh_queue()
        extra = " The video on the platform stays there." if package.get("url") else ""
        self._say(f"Removed '{package.get('title', '') or 'the package'}' from the queue.{extra}")

    def open_on_platform(self) -> None:
        """The chosen package's video on the platform, in the browser."""
        url = str((self.selected_package() or {}).get("url", "") or "")
        if not url:
            self._say("This package is not on the platform yet.")
            return
        opener = getattr(self.api, "open_url", None)
        try:
            if callable(opener):
                opener(url)
            else:
                self.open_external(QUrl(url))
        except ValueError as error:
            self._say(str(error))

    def open_folder(self) -> None:
        """The chosen package's folder (the video, the metadata, the thumbnail) in Explorer."""
        folder = str((self.selected_package() or {}).get("folder", "") or "")
        if not folder:
            self._say("This package has no folder yet.")
            return
        if not Path(folder).is_dir():
            self._say(f"The folder {folder} is not there any more.")
            return
        self.open_external(QUrl.fromLocalFile(folder))


__all__ = ["AppKeysDialog", "CancelFlag", "PublishPanel", "call_with_optional", "can_override", "is_online",
           "limit_lines", "notice_text", "parse_tags"]
