"""Vidu's chat (owner's decisions 69-72, 17 Nov 2026): ONE chat window at the top of the Vidu panel, where the owner
types what he wants - which video, the style, the length, where it goes - and Vidu does it.

What the owner sees, top to bottom:

    Use for       the video and sequence that is open now (the edit works on it), and "AI:" - the engine that plans:
                  Qwen on this PC (Ollama) by default, Claude (CLI) when that provider is there, or the others in
                  Model Settings; a change is saved in the window's AISettings (task "plan") at once
    the messages  his lines on the right, Vidu's replies on the left (plain text bubbles); while an edit runs, short
                  grey progress lines; at the end what changed, with a "What Changed and Why" button
    the input     a few lines; Enter sends, Shift+Enter starts a new line; Send does the same

On Send, Vidu says back in plain words what it read (edit_brief.describe of edit_brief.parse_instruction) and the
edit starts through the ``start`` callback with a ChatRequest - the chat never reaches into the window; the window's
ViduController wires the callbacks and reports back with edit_progress / edit_done / edit_failed / edit_not_started.
A typed follow-up ("make the title bigger", "make it 30 seconds") becomes a new instruction with the earlier one as
context: the new words come first, and the earlier words that say the same thing differently (its old length, say)
are left out, so the new words win. A question ("why did you cut at 1:20?") is sent the same way, marked
``question`` so the controller can answer it in its own way later.

An edit from the chat asks the owner nothing (decision 70, 17 Nov 2026): the AI chosen here answers the video's mode
(a model on this PC: Local; Claude (CLI): Paid at $0) and Vidu decides Preview First or Direct Final Export from the
words, asking the model when they may mean either (AutoEditController._chat_edit, vidu_decide.py). The list offers
no AI that bills each request through an API key (the owner: "no API"). START_DEFAULTS stays for the requests'
record: a value there is a fixed answer the controller may use.

The history of each project is kept in <data>/vidu/chat/<project id>.json (safe_json_store: written atomically, a
damaged file is moved aside and its backup used), the last HISTORY_LIMIT messages; progress lines are not kept.
Nothing here opens a dialog.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import re
import time
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import (QComboBox, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QScrollArea, QSizePolicy,
                               QVBoxLayout, QWidget)

import ui_kit
import ui_theme
from vidu import AGENT_NAME

AGENT = AGENT_NAME
DEFAULT_ENGINE = "ollama"     # Owner's decision 71: Qwen on this PC, through Ollama.
# Cutroom's own llama.cpp model: hidden (the owner, 17 Nov 2026: "not needed, waste of time"; its files were
# deleted from his PC; the code stays unused).
HIDDEN_ENGINES = ("local",)
HISTORY_LIMIT = 300           # Messages kept per project.
CONTEXT_LIMIT = 400           # Characters of the earlier instruction a follow-up carries.
# Fixed answers to Complete Edit's start questions, carried by every request ("" = Vidu decides; see the module text).
START_DEFAULTS = {"finish": "", "ai_mode": ""}
# The fields of an instruction that say what to make (edit_brief.Instruction).
FIELDS = ("goal", "style", "kind", "platform", "length_s", "energy", "mood", "graphics")
# A line with one of these is a new video, not a follow-up of the one before.
NEW_VIDEO_FIELDS = ("goal", "style", "kind", "platform")
QUESTION_WORDS = frozenset("why what how when where which who kya kyun kyon kaise kab kahan".split())

EMPTY_TEXT = (f"Tell {AGENT} what to make: which video, the style, the length and where it goes. For example: "
              "\"make a one-minute Short with captions\". Then you can ask for changes the same way.")
PLACEHOLDER = f"Tell {AGENT} what to make... (Enter sends, Shift+Enter starts a new line)"
ENGINE_TIP = ("Which AI plans the edit. Qwen runs on this PC through Ollama and costs nothing. Claude (CLI) uses "
              "your own Claude Code. The choice is saved for the next edits too.")
BUSY_TEXT = "I am still working on the edit before this one. Send your words again when it is done."
NO_START_TEXT = "The edit could not start here: this window has no editing set up for the chat."


@dataclass
class ChatRequest:
    """What one Send asks for. ``words``: the instruction for Complete Edit (with the earlier one as context for a
    follow-up); ``said``: the owner's own line; ``instruction``: edit_brief's reading of ``words``; ``reply``: what
    Vidu said back; ``goal``: the Auto Edit goal the words name ("" = the controller's own choice)."""
    words: str
    said: str
    instruction: object
    reply: str
    goal: str = ""
    follow_up: bool = False
    question: bool = False
    engine: str = ""
    project_id: str = ""
    defaults: dict = field(default_factory=lambda: dict(START_DEFAULTS))


# ----------------------------------------------------------------------------- reading the words (no widgets)
def _parse(words: str):
    import edit_brief
    return edit_brief.parse_instruction(words)


def _set_fields(instruction) -> set[str]:
    return {name for name in FIELDS if getattr(instruction, name, None)}


# Words that point out a mistake in the last edit (English, Roman Urdu, Urdu / Hindi script).
CORRECTION = re.compile(
    r"\b(wrong|mistake|bad|awful|ugly|useless|garbage|broken|not good|too (big|small|much|many|fast|slow|dark|"
    r"bright|long|short)|covers?|covering|over (his|her|the) face|don'?t|do not|never|stop|remove|no more|"
    r"galat|ghalat|bekaar|bekar|bura|kharab|mat\s+karo|mat\s+karna|nahi\s+chahiye|na\s+karo|nahin\s+chahiye)\b"
    r"|غلط|بیکار|خراب|مت\s*کرو|نہیں\s*چاہیے|गलत|बेकार|खराब|मत\s*करो|नहीं\s*चाहिए", re.IGNORECASE)


def is_correction(words: str) -> bool:
    """Whether the owner's line points out a mistake of the edit (it is kept as a guideline)."""
    return bool(CORRECTION.search(str(words or "")))


def guideline_text(words: str) -> str:
    """The guideline Vidu keeps from the owner's correction, dated, in his own words."""
    said = " ".join(str(words or "").split())[:400]
    return f"The owner pointed out this mistake ({time.strftime('%d %b %Y')}): \"{said}\" - never repeat it."


def is_question(words: str) -> bool:
    words = words.strip()
    first = re.split(r"\W+", words.casefold(), maxsplit=1)[0] if words else ""
    return words.endswith("?") or words.endswith("؟") or first in QUESTION_WORDS


def is_follow_up(instruction, context: str) -> bool:
    """A follow-up refines the video before it: there is one, and the new words name no new kind of video."""
    return bool(context) and not any(getattr(instruction, name, None) for name in NEW_VIDEO_FIELDS)


def without_overridden(earlier: str, new_fields: set[str]) -> str:
    """The earlier words without the phrases that only say what the new words say again (an old length when a new
    one is given): each phrase edit_brief read in them, shortest first, is left out when everything it sets is set by
    the new words too."""
    if not new_fields:
        return earlier
    text = earlier
    for phrase in sorted(set(_parse(earlier).read), key=len):
        sets = _set_fields(_parse(phrase))
        if sets and sets <= new_fields:
            text = re.sub(re.escape(phrase), " ", text, flags=re.IGNORECASE)
    return " ".join(re.sub(r"\s+([,.;:])", r"\1", text).split()).strip(" ,;")


def with_context(said: str, context: str) -> str:
    """The follow-up's words for Complete Edit: the new line first, then the earlier words it does not replace."""
    earlier = without_overridden(context, _set_fields(_parse(said)))
    return f"{said}; {earlier}" if earlier else said


def capped(words: str, limit: int = CONTEXT_LIMIT) -> str:
    """The context kept for the next follow-up: whole parts (between "; ") up to ``limit`` characters."""
    if len(words) <= limit:
        return words
    parts, kept = words.split("; "), []
    for part in parts:
        if len("; ".join([*kept, part])) > limit:
            break
        kept.append(part)
    return "; ".join(kept) if kept else words[:limit]


def understood(request_words: str, *, follow_up: bool) -> tuple[object, str]:
    """(edit_brief's reading of the words, Vidu's reply in plain words)."""
    import edit_brief
    instruction = _parse(request_words)
    sentence = edit_brief.describe(instruction) or "Cutroom will make an edit."
    if sentence.startswith("Cutroom will make"):
        sentence = "I will make" + sentence[len("Cutroom will make"):]
    if follow_up:
        sentence = f"A change to the edit before: {sentence}"
    return instruction, f"{sentence} Starting now."


# ----------------------------------------------------------------------------- engines (AISettings, task "plan")
def engine_options(providers=None) -> list[tuple[str, str]]:
    """(provider id, label) for the engine list: Qwen (Ollama) first and marked default, then a Claude CLI provider
    when one is registered, then the others; never the vision task's "no model"."""
    if providers is None:
        from ai_providers import PROVIDERS as providers
    from ai_providers import NO_MODEL
    cli = re.compile(r"\bcli\b", re.IGNORECASE)
    # Never a provider that bills each request through an API key (the owner, 17 Nov 2026: "no API" - Vidu plans
    # with the models on this PC or with Claude through his subscription).
    ids = [key for key in providers if key not in (NO_MODEL, *HIDDEN_ENGINES)
           and not (providers[key].leaves_pc and providers[key].needs_key)]
    first = [key for key in ids if key == DEFAULT_ENGINE]
    claude_cli = [key for key in ids if key not in first and (cli.search(key.replace("_", " "))
                                                               or cli.search(providers[key].title))]
    rest = [key for key in ids if key not in first and key not in claude_cli]
    labels = []
    for key in first + claude_cli + rest:
        label = "Qwen on this PC (Ollama) - default" if key == DEFAULT_ENGINE else providers[key].title
        labels.append((key, label))
    return labels


# ----------------------------------------------------------------------------- the history (per project)
def history_path(data_dir, project_id: str) -> Path:
    safe = re.sub(r"[^A-Za-z0-9_-]", "_", str(project_id or ""))[:80] or "unsaved"
    return Path(data_dir) / "vidu" / "chat" / f"{safe}.json"


def _valid_history(data) -> bool:
    return isinstance(data, dict) and isinstance(data.get("messages"), list)


def load_history(data_dir, project_id: str) -> dict:
    from safe_json_store import read_store
    data = read_store(history_path(data_dir, project_id), _valid_history,
                      lambda: {"version": 1, "messages": [], "context": ""})
    data["messages"] = [item for item in data["messages"] if isinstance(item, dict) and isinstance(
        item.get("text"), str) and item.get("who") in ("owner", "vidu")]
    data["context"] = str(data.get("context") or "")
    return data


def save_history(data_dir, project_id: str, messages: list, context: str) -> None:
    from safe_json_store import write_store
    kept = [item for item in messages if item.get("kind") != "progress"][-HISTORY_LIMIT:]
    write_store(history_path(data_dir, project_id), {"version": 1, "project": project_id, "context": context,
                                                     "messages": kept}, backups=1)


# ----------------------------------------------------------------------------- widgets
class ChatInput(QPlainTextEdit):
    """The owner's lines: Enter sends (submitted), Shift+Enter starts a new line."""
    submitted = Signal()

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt's name
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                self.insertPlainText("\n")
            else:
                self.submitted.emit()
            event.accept()
            return
        super().keyPressEvent(event)


BUBBLE_WIDEST = 320   # Pixels, until the chat knows its width.
BUBBLE_SHARE = 0.8    # A bubble is at most this share of the chat's width.
BUBBLE_TOKENS = {"owner": ("accent", 70), "reply": ("surface.raised", None), "done": ("state.ok", 45),
                 "failed": ("state.danger", 45)}


def _css(token: str, alpha: int | None) -> str:
    colour = ui_theme.color(token, alpha)
    return f"rgba({colour.red()}, {colour.green()}, {colour.blue()}, {colour.alpha()})"


class Bubble(QLabel):
    """One message in plain text (never read as HTML), selectable."""

    def __init__(self, message: dict, parent=None):
        super().__init__(message["text"], parent)
        self.message = message
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setWordWrap(True)
        self.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
        who = "You" if message["who"] == "owner" else AGENT
        self.setAccessibleName(f"{who}: {message['text'][:120]}")
        kind = message.get("kind", "reply")
        if kind == "progress":
            self.setProperty("role", "caption")
            return
        token, alpha = BUBBLE_TOKENS["owner" if message["who"] == "owner" else kind if kind in BUBBLE_TOKENS
                                     else "reply"]
        self.setStyleSheet(f"QLabel {{ background: {_css(token, alpha)}; border-radius: {ui_kit.RADIUS_CARD}px; "
                           f"padding: {ui_kit.SPACE[1]}px; }}")

    def set_widest(self, pixels: int) -> None:
        """The widest the bubble may be (a share of the chat's width); a short message stays narrow."""
        self._widest = max(80, int(pixels))
        self.updateGeometry()

    def sizeHint(self):  # noqa: N802 - Qt's name
        from PySide6.QtCore import QSize
        padding = 2 * ui_kit.SPACE[1] + 4
        natural = max((self.fontMetrics().horizontalAdvance(line) for line in self.text().splitlines() or [""]),
                      default=0) + padding
        width = min(natural, getattr(self, "_widest", BUBBLE_WIDEST))
        return QSize(width, self.heightForWidth(width) if self.wordWrap() else super().sizeHint().height())


class ViduChat(QWidget):
    """The chat at the top of the Vidu panel (see the module text)."""
    engineChanged = Signal(str)  # The provider id the owner chose (already saved in AISettings when one is given).

    def __init__(self, parent=None, *, data_dir=None, settings=None, start: Callable | None = None,
                 explain: Callable | None = None, quick: Callable | None = None, defaults: dict | None = None):
        """``start(request)``: begins the edit (the controller); ``explain()``: shows What Changed and Why;
        ``quick(words)``: a sentence when the words were a quick command that already ran (no edit then), else None;
        ``settings``: the window's AISettings (the engine is read from and saved to it); ``data_dir``: where the
        history is kept (none: nothing is kept)."""
        super().__init__(parent)
        self.data_dir = Path(data_dir) if data_dir is not None else None
        self.settings = settings
        self.defaults = dict(START_DEFAULTS if defaults is None else defaults)
        self._start, self._explain, self._quick = start, explain, quick
        self.project_id = ""
        self.messages: list[dict] = []
        self.context = ""
        self.busy = False
        self._last_progress = ""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(ui_kit.SPACE[1])
        layout.addLayout(self._header())
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setMinimumHeight(70)  # The panel's handle gives it more room; never over the timeline.
        self.scroll.setAccessibleName(f"Chat with {AGENT}")
        body = QWidget()
        self.column = QVBoxLayout(body)
        self.column.setContentsMargins(ui_kit.SPACE[1], ui_kit.SPACE[1], ui_kit.SPACE[1], ui_kit.SPACE[1])
        self.column.setSpacing(ui_kit.SPACE[1])
        self.empty = ui_kit.EmptyState(EMPTY_TEXT)
        self.column.addWidget(self.empty)
        self.column.addStretch(1)
        self.scroll.setWidget(body)
        bar = self.scroll.verticalScrollBar()
        bar.rangeChanged.connect(lambda _low, high: bar.setValue(high))  # The newest message stays in sight.
        layout.addWidget(self.scroll, 1)
        row = QHBoxLayout()
        row.setSpacing(ui_kit.SPACE[1])
        self.input = ChatInput()
        self.input.setPlaceholderText(PLACEHOLDER)
        self.input.setAccessibleName(f"Your words for {AGENT}")
        self.input.setTabChangesFocus(True)
        self.input.setFixedHeight(self.input.fontMetrics().lineSpacing() * 3 + 2 * ui_kit.SPACE[1] + 4)
        self.input.submitted.connect(self.send)
        self.send_button = QPushButton("Send")
        self.send_button.setAccessibleName("Send")
        self.send_button.setToolTip(f"Send your words to {AGENT} (Enter does the same).")
        self.send_button.setProperty("primary", True)
        self.send_button.clicked.connect(lambda _checked=False: self.send())
        row.addWidget(self.input, 1)
        row.addWidget(self.send_button, 0, Qt.AlignmentFlag.AlignBottom)
        layout.addLayout(row)
        self.refresh_engines()

    # ----- the header: Use for, the engine
    def _header(self) -> QVBoxLayout:
        column = QVBoxLayout()
        column.setSpacing(ui_kit.SPACE[0])
        self.target = ui_kit.caption("Use for: no video is open.")
        self.target.setAccessibleName("Use for")
        self.target.setToolTip("The edit works on the video and sequence that are open now.")
        column.addWidget(self.target)
        row = QHBoxLayout()
        row.setSpacing(ui_kit.SPACE[1])
        column.addLayout(row)
        engine_label = ui_kit.caption("AI:")
        row.addWidget(engine_label)
        self.engine = QComboBox()
        self.engine.setAccessibleName("AI that plans the edit")
        self.engine.setToolTip(ENGINE_TIP)
        engine_label.setBuddy(self.engine)
        self.engine.activated.connect(self._engine_chosen)
        self.engine.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.engine.setMinimumContentsLength(16)
        row.addWidget(self.engine, 1)
        return column

    def set_callbacks(self, *, start: Callable | None = None, explain: Callable | None = None,
                      quick: Callable | None = None) -> None:
        if start is not None:
            self._start = start
        if explain is not None:
            self._explain = explain
        if quick is not None:
            self._quick = quick

    def set_target(self, project_id: str, video: str, sequence: str = "") -> None:
        """The open video and sequence ("Use for"); a different project brings its own history."""
        words = video or "Untitled video"
        self.target.setText(f"Use for: {words}" + (f" - sequence \"{sequence}\"" if sequence else ""))
        project_id = str(project_id or "")
        if project_id != self.project_id:
            self.project_id = project_id
            self._load()

    def refresh_engines(self) -> None:
        """Fill the engine list again (a provider registered later appears), keeping the current choice - the one
        saved in the settings when there is one (the list may have been filled before the window gave the settings,
        and its first entry then is not the owner's choice)."""
        saved = self.settings is not None and self.settings.chosen("plan")
        current = self._saved_engine() if saved else (self.engine.currentData() or DEFAULT_ENGINE)
        self.engine.blockSignals(True)
        self.engine.clear()
        for key, label in engine_options():
            self.engine.addItem(label, key)
        index = self.engine.findData(current)
        self.engine.setCurrentIndex(index if index >= 0 else max(0, self.engine.findData(DEFAULT_ENGINE)))
        self.engine.blockSignals(False)

    def _saved_engine(self) -> str:
        if self.settings is not None and self.settings.chosen("plan"):
            return self.settings.choice("plan")["provider"]
        return DEFAULT_ENGINE

    def current_engine(self) -> str:
        return self.engine.currentData() or DEFAULT_ENGINE

    def _engine_chosen(self, _index: int = 0) -> None:
        key = self.current_engine()
        self._save_engine(key)
        self.add("vidu", f"I will plan with {self.engine.currentText().removesuffix(' - default')} from now on.")
        self.engineChanged.emit(key)

    def choose_engine(self, key: str) -> None:
        """Choose an engine as the owner would in the list (the controller, tests)."""
        index = self.engine.findData(key)
        if index < 0:
            raise ValueError(f"There is no AI called '{key}' here.")
        self.engine.setCurrentIndex(index)
        self._engine_chosen(index)

    def _save_engine(self, key: str) -> None:
        if self.settings is None:
            return
        from ai_providers import PROVIDERS
        stored = self.settings.choice("plan") if self.settings.chosen("plan") else {}
        same = stored.get("provider") == key
        info = PROVIDERS[key]
        self.settings.choose("plan", key, stored.get("model", "") if same else info.model,
                             stored.get("endpoint", "") if same else info.endpoint)

    def ensure_engine(self) -> None:
        """Before the first edit: when the owner never chose an AI, the one shown (Qwen) is saved, so the edit uses
        what the list says."""
        if self.settings is not None and not self.settings.chosen("plan"):
            self._save_engine(self.current_engine())

    # ----- sending
    def send(self, words: str | None = None) -> ChatRequest | None:
        """The owner's line: said back in plain words, then the edit starts through ``start``. Returns the request
        (None when nothing was sent)."""
        said = " ".join((self.input.toPlainText() if words is None else words).split())
        if not said:
            return None
        if self.busy:
            self.add("vidu", BUSY_TEXT)
            return None
        self.input.clear()
        self.add("owner", said)
        if self._quick is not None:
            done = self._quick(said)
            if done:
                self.add("vidu", str(done))
                return None
        reading = _parse(said)
        follow_up = is_follow_up(reading, self.context)
        words_out = with_context(said, self.context) if follow_up else said
        instruction, reply = understood(words_out, follow_up=follow_up)
        request = ChatRequest(words=words_out, said=said, instruction=instruction, reply=reply,
                              goal=getattr(instruction, "goal", "") or "", follow_up=follow_up,
                              question=is_question(said), engine=self.current_engine(), project_id=self.project_id,
                              defaults=dict(self.defaults))
        self.context = capped(words_out)
        self.add("vidu", reply)
        if self._start is None:
            self.add("vidu", NO_START_TEXT, kind="failed")
            return request
        self.ensure_engine()
        self.busy = True
        self._last_progress = ""
        try:
            self._start(request)
        except ValueError as error:
            self.edit_failed(str(error))
        return request

    # ----- what the controller reports
    def edit_progress(self, words: str) -> None:
        """A progress line of the running edit (a number that only counts up replaces the line before it)."""
        words = " ".join(str(words or "").split())
        if not words or not self.busy or words == self._last_progress:
            return
        self._time_step(words)
        shape = re.sub(r"\d+", "#", words)
        last = self.messages[-1] if self.messages else None
        if last is not None and last.get("kind") == "progress" and re.sub(r"\d+", "#", last["text"]) == shape:
            self._remove_last()
        self._last_progress = words
        self.add("vidu", words, kind="progress")

    STEPS_LOG = "steps.log"
    STEPS_LOG_LIMIT = 2_000_000  # Bytes; a longer log starts again.

    def _time_step(self, words: str) -> None:
        """Each progress line with its time in <data>/vidu/steps.log, so the time an edit spends on each step can
        be measured (PLAN_FINISHED_PRODUCT.md stage 4: the first proof run took 59 minutes for a 54 s video and
        nothing said where). Never stops the edit."""
        if self.data_dir is None:
            return
        path = Path(self.data_dir) / "vidu" / self.STEPS_LOG
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            mode = "w" if path.is_file() and path.stat().st_size > self.STEPS_LOG_LIMIT else "a"
            with path.open(mode, encoding="utf-8") as stream:
                stream.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')}\t{self.project_id}\t{words}\n")
        except OSError:
            pass

    def edit_done(self, summary: str, *, changed: bool = True) -> None:
        """The edit ended: a short summary and, when something changed, the What Changed and Why button."""
        self.busy = False
        summary = " ".join(str(summary or "").split())
        last = self.messages[-1] if self.messages else None
        if summary and last is not None and last.get("kind") == "progress" and last["text"] == summary:
            self._remove_last()  # The status line that said it already (the controller relays both).
        if changed:
            text = "Done. " + (summary or "The edit is on the timeline. Ctrl+Z undoes it.")
        else:
            text = "I finished, but nothing was changed." + (f" {summary}" if summary else "")
        self.add("vidu", text, kind="done" if changed else "reply", explain=changed and self._explain is not None)

    def edit_failed(self, message: str) -> None:
        self.busy = False
        self.add("vidu", "The edit stopped: " + (" ".join(str(message or "").split()) or "no reason was given."),
                 kind="failed")

    def edit_not_started(self, reason: str = "") -> None:
        """The edit did not begin (the start question was closed, or Auto Edit was not ready)."""
        self.busy = False
        reason = " ".join(str(reason or "").split())
        self.add("vidu", "The edit did not start." + (f" {reason}" if reason else ""))

    # ----- messages
    def add(self, who: str, text: str, *, kind: str = "", explain: bool = False) -> dict:
        message = {"who": who, "text": str(text), "kind": kind or ("line" if who == "owner" else "reply"),
                   "time": time.strftime("%Y-%m-%d %H:%M")}
        self.messages.append(message)
        self._show(message, explain=explain)
        if message["kind"] != "progress":
            self._save()
        return message

    def replace_progress(self, previous: dict | None, text: str) -> dict:
        """A progress line that moves on: ``previous`` (a message this returned before) goes when it is still the
        last line, then ``text`` is added as a progress line. Returns the new message."""
        if previous is not None and self.messages and self.messages[-1] is previous \
                and previous.get("kind") == "progress":
            self._remove_last()
        return self.add("vidu", text, kind="progress")

    def _remove_last(self) -> None:
        self.messages.pop()
        index = self.column.count() - 2  # The last row before the stretch.
        if index >= 1:
            item = self.column.takeAt(index)
            if item.widget() is not None:
                item.widget().hide()
                item.widget().deleteLater()

    def _show(self, message: dict, *, explain: bool = False) -> None:
        self.empty.setVisible(False)
        row = QWidget()
        line = QHBoxLayout(row)
        line.setContentsMargins(0, 0, 0, 0)
        bubble = Bubble(message)
        if message["who"] == "owner":
            line.addStretch(1)
            line.addWidget(bubble)
        else:
            column = QVBoxLayout()
            column.setSpacing(ui_kit.SPACE[0])
            column.addWidget(bubble)
            if explain:
                button = QPushButton("What Changed and Why")
                button.setAccessibleName("What Changed and Why")
                button.setToolTip("Every change of this edit with its reason, in a window beside your work.")
                button.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
                button.clicked.connect(lambda _checked=False: self._explain() if self._explain else None)
                column.addWidget(button, 0, Qt.AlignmentFlag.AlignLeft)
                row.explain_button = button
            line.addLayout(column)
            line.addStretch(1)
        row.bubble = bubble
        bubble.set_widest(self._widest())
        self.column.insertWidget(self.column.count() - 1, row)

    def _widest(self) -> int:
        width = self.scroll.viewport().width()
        return int(width * BUBBLE_SHARE) if width > 100 else BUBBLE_WIDEST

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt's name
        super().resizeEvent(event)
        widest = self._widest()
        for row in self.rows():
            row.bubble.set_widest(widest)

    def rows(self) -> list[QWidget]:
        """The message rows shown, oldest first."""
        return [self.column.itemAt(index).widget() for index in range(1, self.column.count() - 1)
                if self.column.itemAt(index).widget() is not None]

    def _clear_rows(self) -> None:
        while self.column.count() > 2:
            item = self.column.takeAt(1)
            if item.widget() is not None:
                item.widget().hide()
                item.widget().deleteLater()

    # ----- the history
    def _load(self) -> None:
        self._clear_rows()
        self.busy = False
        self.messages, self.context = [], ""
        if self.data_dir is not None and self.project_id:
            data = load_history(self.data_dir, self.project_id)
            self.messages, self.context = data["messages"], data["context"]
        for message in self.messages[-200:]:
            self._show(message)
        self.empty.setVisible(not self.messages)

    def _save(self) -> None:
        if self.data_dir is None or not self.project_id:
            return
        try:
            save_history(self.data_dir, self.project_id, self.messages, self.context)
        except OSError as error:
            import logging
            logging.getLogger("cutroom").warning("Vidu's chat could not be saved: %s", error)

    def focus_input(self) -> None:
        """Window > Chat with Vidu: the cursor in the words box."""
        self.input.setFocus(Qt.FocusReason.ShortcutFocusReason)


class EditWatcher(QObject):
    """Follows one edit for the chat, through three questions the controller answers (nothing of the window is
    read here): ``busy()`` - is the edit still working (its job or its chain); ``status()`` - the window's status
    line now; ``marker()`` - something that changes when an edit is applied (Auto Edit's last_change). Progress words
    go to the chat through ``progress(words)`` (connect the job's progress and the status line to it)."""

    def __init__(self, chat: ViduChat, *, busy: Callable[[], bool], status: Callable[[], str],
                 marker: Callable[[], object], interval_ms: int = 500, parent=None):
        super().__init__(parent if parent is not None else chat)
        self.chat, self._busy, self._status, self._marker = chat, busy, status, marker
        self._before = None
        self.watching = False
        self.timer = QTimer(self)
        self.timer.setInterval(int(interval_ms))
        self.timer.timeout.connect(self.check)

    def begin(self) -> None:
        """Call just BEFORE the edit is started: remembers the marker; progress words are shown from now on (the
        first job's words come before the start call returns)."""
        self._before = self._marker()
        self.watching = True

    def started(self) -> bool:
        """Call just AFTER the start call returned: when nothing is working, the edit did not start (the start
        question was closed, or Auto Edit was not ready) and the chat says so with the status line's words."""
        if not self._busy():
            self.watching = False
            if self._marker() is not self._before:  # Done at once (nothing ran on a worker).
                self.chat.edit_done(self._status(), changed=True)
            else:
                self.chat.edit_not_started(self._status())
            return False
        self.timer.start()
        return True

    def progress(self, words: str, *_fraction) -> None:
        if self.watching:
            self.chat.edit_progress(words)

    def check(self) -> None:
        if not self.watching or self._busy():
            return
        self.watching = False
        self.timer.stop()
        changed = self._marker() is not self._before
        self.chat.edit_done(self._status(), changed=changed)


__all__ = ["ChatInput", "ChatRequest", "DEFAULT_ENGINE", "EditWatcher", "START_DEFAULTS", "ViduChat", "engine_options",
           "history_path", "is_follow_up", "is_question", "load_history", "save_history", "with_context",
           "without_overridden"]
