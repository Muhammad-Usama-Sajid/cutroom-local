"""The Vidu panel (owner's Build Addendum r3 section 12.6; order of work step 10, Phase A): one docked panel that
brings Vidu's learning together.

    Inbox      "Vidu noticed" cards waiting for a decision: what was noticed, the evidence, the proposed rule in plain
               words and its exact form, its scope and a preview; Approve, Edit and Approve, Reject, Remind Later
    Rules      starter, approved and disabled rules with search and filters, conflicts, history and rollback
    Memory     what Vidu remembers (the Memory panel of section 2.4 as a tab): source and date of each item, edit,
               switch off, forget, export and import
    Improving  the "What's improving" report
    Why        the traces of this project's runs: which rules and memories shaped each decision

The panel only shows and asks: every request goes out through ``requested(action, argument)`` and the window's
ViduController carries it out (rule and memory changes run as the rule.* and memory.* commands).

Above the tabs sits the Ask row (plan v2 Phase C "Natural-language quick commands, then voice"; decisions P19,
Q22): a typed request is first tried as a quick command by fixed rules (quick_commands.understand); a match shows
its sentence and runs through the command layer in the window (QuickRunner: one undo, source "quick"); no match
shows what was not understood with the nearest examples and goes on as ``requested("ask", text)`` - the existing
path for Vidu / the model. Hold to Talk (voice_commands.PushToTalk) records from the default microphone only
while the button is held, turns the sound into words offline, shows them and runs them the same way.
"""

from __future__ import annotations

import html
import json

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout,
                               QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox,
                               QPlainTextEdit, QPushButton, QScrollArea, QSpinBox, QSplitter, QTabWidget,
                               QTextBrowser,
                               QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from flow_layout import FlowLayout
from vidu import AGENT_NAME, text

TABS = ("inbox", "rules", "memory", "improving", "why")


def _hint(words: str) -> QLabel:
    label = QLabel(words)
    label.setWordWrap(True)
    label.setProperty("role", "caption")
    return label


def _button(title: str, action: str, emit, argument=lambda: "", tip: str = "") -> QPushButton:
    button = QPushButton(title)
    button.setAccessibleName(title.rstrip("."))
    if tip:
        button.setToolTip(tip)
    button.clicked.connect(lambda _checked=False: emit(action, argument()))
    return button


def _esc(value) -> str:
    return html.escape(str(value))


class ViduPanel(QWidget):
    requested = Signal(str, str)   # (action, argument): see ViduController.handle

    def __init__(self, parent=None, host=None):
        """``host``: where quick commands run (the main window: its editor, selection, playhead); by default the
        panel's top-level window."""
        super().__init__(parent)
        self._cards: dict[str, object] = {}
        self._rules: dict[str, object] = {}
        self._memories: dict[str, object] = {}
        self._traces: dict[str, object] = {}
        self._host_object = host
        self._voice = None
        # The whole panel scrolls when its dock is short (the owner's screenshot, 17 Nov 2026: the chat, the tools
        # and the tabs ran over the timeline below the dock); a handle shares the room between the chat and the tabs.
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        outer.addWidget(self.scroll)
        body = QWidget()
        self.scroll.setWidget(body)
        layout = QVBoxLayout(body)
        layout.setContentsMargins(6, 6, 6, 6)
        # One short line (the long explanation is its tooltip): the room goes to the chat and the tools.
        intro = _hint(f"Tell {AGENT_NAME} what to make in the chat. Tools: one job at a time. Inbox, Rules, Memory: "
                      f"what {AGENT_NAME} learned from you.")
        intro.setToolTip(text("panel_intro") + "\n\n" + text("principles"))
        layout.addWidget(intro)
        from vidu_chat import ViduChat
        self.chat = ViduChat(self)  # The owner's decision 69: the one chat window, at the top.
        lower = QWidget()
        lower_layout = QVBoxLayout(lower)
        lower_layout.setContentsMargins(0, 0, 0, 0)
        lower_layout.addWidget(self._ask_row())
        self.tabs = QTabWidget()
        self.tabs.setAccessibleName(f"{AGENT_NAME} tabs")
        self.tabs.setDocumentMode(True)
        lower_layout.addWidget(self.tabs, 1)
        self.split = QSplitter(Qt.Orientation.Vertical)
        self.split.setChildrenCollapsible(False)
        self.split.addWidget(self.chat)
        lower_scroll = QScrollArea()  # The tabs shrink and scroll first, so the chat's box always fits.
        lower_scroll.setWidgetResizable(True)
        lower_scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        lower_scroll.setWidget(lower)
        self.split.addWidget(lower_scroll)
        self.split.setStretchFactor(0, 2)
        self.split.setStretchFactor(1, 3)
        self.split.setSizes([240, 360])  # The chat smaller at first; the handle gives it more.
        layout.addWidget(self.split, 1)
        self.tabs.addTab(self._inbox_tab(), text("tab_inbox"))
        self.tabs.addTab(self._rules_tab(), text("tab_rules"))
        self.tabs.addTab(self._memory_tab(), text("tab_memory"))
        self.tabs.addTab(self._improving_tab(), text("tab_improving"))
        self.tabs.addTab(self._why_tab(), text("tab_why"))
        self.tab_names = list(TABS)  # In the tabs' order; "tools" first once add_tools() put the tools in.
        self.tabs.currentChanged.connect(
            lambda index: self.requested.emit("tab", self.tab_names[index]) if 0 <= index < len(self.tab_names)
            else None)

    def show_tab(self, name: str) -> None:
        if name in self.tab_names:
            self.tabs.setCurrentIndex(self.tab_names.index(name))

    def add_tools(self, tools: QWidget, title: str = "Tools") -> None:
        """Auto Edit's tools (Clean a talk, Make, Captions ...) as the panel's first tab: Vidu and Auto Edit are one
        panel (the owner, 17 Nov 2026). The chat above is the one way to start or change an edit."""
        self.tabs.blockSignals(True)
        self.tabs.insertTab(0, tools, title)
        self.tab_names.insert(0, "tools")
        self.tabs.setCurrentIndex(0)
        self.tabs.blockSignals(False)
        self.tools = tools

    # ----------------------------------------------------------------------------- Ask: quick commands and voice
    def _ask_row(self) -> QWidget:
        box = QWidget()
        column = QVBoxLayout(box)
        column.setContentsMargins(0, 0, 0, 4)
        column.setSpacing(4)
        row = QHBoxLayout()
        self.ask_edit = QLineEdit()
        self.ask_edit.setAccessibleName(f"Tell {AGENT_NAME} what to do")
        self.ask_edit.setPlaceholderText("Tell Vidu what to do: remove pauses longer than 1 s, split here, undo...")
        self.ask_edit.setToolTip("A short request in English, Urdu or Hindi becomes one command at once, without a "
                                 "model. When it is not clear, nothing is done and the nearest examples are shown.")
        self.ask_edit.returnPressed.connect(self.ask)
        self.ask_button = QPushButton("Do It")
        self.ask_button.setAccessibleName("Do It")
        self.ask_button.clicked.connect(lambda _checked=False: self.ask())
        self.talk_button = QPushButton("Hold to Talk")
        self.talk_button.setAccessibleName("Hold to Talk")
        self.talk_button.setToolTip("Hold the button, say a command in Urdu, English or Hindi, and let go: the words "
                                    "run as a quick command. Recorded only while held; nothing is kept.")
        self.talk_button.pressed.connect(self._talk_pressed)
        self.talk_button.released.connect(self._talk_released)
        row.addWidget(self.ask_edit, 1)
        row.addWidget(self.ask_button)
        row.addWidget(self.talk_button)
        # One place to type: the chat above. The old line stays for ask() (tests, Hold to Talk's words) but hidden.
        self.ask_edit.setVisible(False)
        self.ask_button.setVisible(False)
        column.addLayout(row)
        self.answer = _hint("")
        self.answer.setAccessibleName(f"{AGENT_NAME}'s answer")
        self.answer.setVisible(False)
        column.addWidget(self.answer)
        return box

    def quick_host(self):
        """The window the quick commands act in: the one given at construction, else the panel's top-level window."""
        return self._host_object if self._host_object is not None else self.window()

    def quick_reply(self, words: str) -> str | None:
        """The chat's first try: a quick command the rules understand runs now and its sentence is the reply;
        None when the words are no quick command (the chat then starts the edit)."""
        import quick_commands
        found = quick_commands.understand(words)
        if not found.understood:
            return None
        host = self.quick_host()
        if host is None or getattr(host, "editor", None) is None:
            return found.sentence + " Not done: no open project."
        try:
            return quick_commands.QuickRunner(host).run(found, done=lambda sentence: self.chat.add("vidu", sentence))
        except ValueError as error:
            return f"{found.sentence} Not done: {error}"

    def _answer(self, sentence: str) -> None:
        self.answer.setText(sentence)
        self.answer.setVisible(bool(sentence))

    def ask(self, words: str | None = None, *, heard: bool = False) -> bool:
        """The typed (or heard) request: a quick command when the rules understand it, else the existing path.
        Returns True when a command ran."""
        import quick_commands
        words = (self.ask_edit.text() if words is None else words).strip()
        if not words:
            return False
        prefix = f'Heard "{words}". ' if heard else ""
        understood = quick_commands.understand(words)
        if not understood.understood:
            self._answer(prefix + understood.sentence)
            self.requested.emit("ask", words)  # The existing path (Vidu / the model) takes it from here.
            return False
        self._answer(prefix + understood.sentence)
        host = self.quick_host()
        if host is None or getattr(host, "editor", None) is None:
            self._answer(prefix + understood.sentence + " Not done: no open project.")
            return False
        try:
            result = quick_commands.QuickRunner(host).run(understood, done=self._answer)
        except ValueError as error:
            self._answer(f"{prefix}{understood.sentence} Not done: {error}")
            return False
        self._answer(prefix + result)
        self.ask_edit.clear()
        status = getattr(host, "statusBar", None)
        if callable(status):
            try:
                status().showMessage(f"{AGENT_NAME}: {result}", 8000)
            except (AttributeError, RuntimeError, TypeError):
                pass
        return True

    # ----- Hold to Talk (voice_commands): recorded only while the button is held, never always-on
    def _voice_ready(self):
        """The push-to-talk helper, made on first use. None when this PC cannot (the reason is shown) or when the
        first-time note about the microphone was just shown (the owner holds the button again)."""
        if self._voice is not None:
            return self._voice
        import voice_commands
        host = self.quick_host()
        data_dir = getattr(host, "data_dir", None)
        found = voice_commands.availability(data_dir)
        if not found["ok"]:
            self.talk_button.setToolTip(found["reason"])
            self._answer(found["reason"])
            return None
        if not voice_commands.note_shown(data_dir):
            voice_commands.mark_note_shown(data_dir)
            self._microphone_note()
            self._answer("Now hold the button again, say the command, and let go.")
            return None
        self._voice = voice_commands.PushToTalk(found["model"], data_dir=data_dir, parent=self)
        self._voice.heard.connect(self._heard)
        self._voice.failed.connect(self._answer)
        self._voice.state.connect(self._voice_state)
        return self._voice

    def _microphone_note(self) -> None:
        import voice_commands
        QMessageBox.information(self, f"{AGENT_NAME} - Hold to Talk", voice_commands.MICROPHONE_NOTE)

    def _talk_pressed(self) -> None:
        voice = self._voice_ready()
        if voice is not None:
            voice.press()

    def _talk_released(self) -> None:
        if self._voice is not None:
            self._voice.release()

    def _voice_state(self, state: str) -> None:
        self.talk_button.setText({"recording": "Listening... let go to run", "transcribing": "Working out the words..."}
                                 .get(state, "Hold to Talk"))
        self.ask_button.setEnabled(state == "idle")

    def _heard(self, words: str) -> None:
        """Hold to Talk's words: a quick command runs at once; other words go on through requested("ask") to the
        controller, which puts them into the chat (vidu_window.ViduController._ask)."""
        self.ask_edit.setText(words)
        self.ask(words, heard=True)

    # ----------------------------------------------------------------------------- Inbox
    def _inbox_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 6, 0, 0)
        self.inbox_empty = _hint(text("inbox_empty"))
        layout.addWidget(self.inbox_empty)
        split = QSplitter(Qt.Orientation.Vertical)
        self.inbox = QListWidget()
        self.inbox.setAccessibleName("Suggestions")
        self.inbox.setWordWrap(True)
        self.inbox.currentItemChanged.connect(lambda item, _old: self.requested.emit(
            "card", item.data(Qt.ItemDataRole.UserRole) if item else ""))
        split.addWidget(self.inbox)
        self.card = QTextBrowser()
        self.card.setAccessibleName("Suggestion details")
        self.card.setOpenExternalLinks(False)
        split.addWidget(self.card)
        split.setSizes([120, 260])
        layout.addWidget(split, 1)
        row = FlowLayout()
        emit = self.requested.emit
        current = self.current_card
        self.card_buttons = [_button(text("approve"), "approve", emit, current),
                             _button(text("edit_approve"), "edit_approve", emit, current),
                             _button(text("reject"), "reject", emit, current),
                             _button(text("remind_later"), "later", emit, current)]
        for button in self.card_buttons:
            button.setEnabled(False)
            row.addWidget(button)
        layout.addLayout(row)
        return page

    def current_card(self) -> str:
        item = self.inbox.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else ""

    def set_inbox(self, cards) -> None:
        selected = self.current_card()
        self._cards = {card.id: card for card in cards}
        self.inbox.blockSignals(True)
        self.inbox.clear()
        for card in cards:
            label = ("Remember? " if card.kind == "spelling" else f"{text('noticed')}: ") + card.sentence
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, card.id)
            item.setToolTip(card.plain_rule())
            self.inbox.addItem(item)
            if card.id == selected:
                self.inbox.setCurrentItem(item)
        self.inbox.blockSignals(False)
        self.inbox_empty.setVisible(not cards)
        self.tabs.setTabText(self.tab_names.index("inbox"),  # By name: the Tools tab may come first.
                             text("tab_inbox") + (f" ({len(cards)})" if cards else ""))
        if self.inbox.currentItem() is None:
            self.card.setHtml("")
            for button in self.card_buttons:
                button.setEnabled(False)

    def show_card(self, card, preview: dict | None = None) -> None:
        for button in self.card_buttons:
            button.setEnabled(card is not None)
        if card is None:
            self.card.setHtml("")
            return
        parts = [f"<p><b>{_esc(text('noticed') if card.kind != 'spelling' else 'Remember?')}</b>: "
                 f"{_esc(card.sentence)}</p>", f"<p><b>{_esc(text('card_evidence'))}</b></p><ul>"]
        for item in card.evidence[-6:]:
            pictures = "".join(f'<img src="{_esc(path)}" width="96"> ' for path in item.get("pictures", [])[:2])
            where = " - ".join(part for part in (item.get("project", ""), item.get("sequence", "")) if part)
            parts.append(f"<li>{_esc(where or 'a project')}, {_esc(item.get('time', ''))}: {_esc(item.get('what', ''))}"
                         f"{'<br>' + pictures if pictures else ''}</li>")
        parts.append("</ul>")
        if card.target == "memory":
            parts.append(f"<p><b>{_esc(text('card_rule'))}</b> {_esc(card.proposal.get('text', ''))}</p>")
        else:
            parts.append(f"<p><b>{_esc(text('card_rule'))}</b> {_esc(card.plain_rule())}<br>"
                         f"<span style='color:#888'>{_esc(card.exact())}</span></p>")
        parts.append(f"<p><b>{_esc(text('card_scope'))}</b> {_esc(card.scope_text())}</p>")
        if preview:
            lines = "".join(f"<li>{_esc(line)}</li>" for line in preview.get("lines", []))
            parts.append(f"<p><b>{_esc(text('card_preview'))}</b> {_esc(preview.get('project', ''))}</p><ul>{lines}</ul>")
        self.card.setHtml("".join(parts))

    # ----------------------------------------------------------------------------- Rules
    def _rules_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 6, 0, 0)
        layout.addWidget(_hint(text("rules_intro")))
        filters = QHBoxLayout()
        self.rule_search = QLineEdit()
        self.rule_search.setPlaceholderText("Search rules")
        self.rule_search.setAccessibleName("Search rules")
        self.rule_search.textChanged.connect(lambda _text: self._fill_rules())
        self.rule_filter = QComboBox()
        self.rule_filter.setAccessibleName("Show rules")
        for label, key in (("All rules", "all"), ("Active", "active"), ("Switched off", "disabled"),
                           ("Starter", "starter"), ("Approved by you", "approved"), ("In conflict", "conflict")):
            self.rule_filter.addItem(label, key)
        self.rule_filter.currentIndexChanged.connect(lambda _index: self._fill_rules())
        filters.addWidget(self.rule_search, 1)
        filters.addWidget(self.rule_filter)
        layout.addLayout(filters)
        self.conflict_note = _hint("")
        self.conflict_note.setVisible(False)
        layout.addWidget(self.conflict_note)
        self.rule_tree = QTreeWidget()
        self.rule_tree.setAccessibleName("Rules")
        self.rule_tree.setHeaderLabels(["Rule", "Kind", "Applies to", "From", "Status", "Used"])
        self.rule_tree.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.rule_tree.itemDoubleClicked.connect(lambda item, _c: self.requested.emit("rule_edit", self.current_rule()))
        self.rule_tree.itemSelectionChanged.connect(self._rule_selected)
        layout.addWidget(self.rule_tree, 1)
        self.rule_detail = _hint("")
        layout.addWidget(self.rule_detail)
        row = FlowLayout()
        emit, current = self.requested.emit, self.current_rule
        for title, action in (("New Rule...", "rule_new"), ("Edit...", "rule_edit"), ("Switch On / Off", "rule_toggle"),
                              ("Delete", "rule_delete"), ("History...", "rule_history"),
                              ("Restore Deleted...", "rule_restore")):
            row.addWidget(_button(title, action, emit, current))
        layout.addLayout(row)
        self._conflicts = []
        return page

    def current_rule(self) -> str:
        item = self.rule_tree.currentItem()
        return item.data(0, Qt.ItemDataRole.UserRole) or "" if item else ""

    def set_rules(self, rules, conflicts) -> None:
        self._rules = {rule.id: rule for rule in rules}
        self._conflicts = conflicts
        self.conflict_note.setVisible(bool(conflicts))
        if conflicts:
            lines = [text("rules_conflicts", count=len(conflicts))] + [
                f"'{winner.name}' wins over '{loser.name}': {reason}." for winner, loser, reason in conflicts[:4]]
            self.conflict_note.setText("\n".join(lines))
        self._fill_rules()

    def _fill_rules(self) -> None:
        selected = self.current_rule()
        search = self.rule_search.text().strip().casefold()
        show = self.rule_filter.currentData()
        in_conflict = {rule.id for pair in self._conflicts for rule in pair[:2]}
        self.rule_tree.clear()
        areas: dict[str, QTreeWidgetItem] = {}
        for rule in sorted(self._rules.values(), key=lambda r: (r.area, r.name)):
            if search and search not in f"{rule.name} {rule.description} {rule.id}".casefold():
                continue
            if (show == "active" and not rule.active) or (show == "disabled" and rule.active) \
                    or (show == "starter" and rule.source != "starter") \
                    or (show == "approved" and rule.source == "starter") or (show == "conflict" and rule.id not in in_conflict):
                continue
            parent = areas.get(rule.area)
            if parent is None:
                parent = areas[rule.area] = QTreeWidgetItem([rule.area])
                parent.setFlags(parent.flags() & ~Qt.ItemFlag.ItemIsSelectable)
                self.rule_tree.addTopLevelItem(parent)
            source = {"starter": "starter", "suggestion": "your approval", "owner": "you"}.get(rule.source, rule.source)
            used = rule.stats.get("used", 0) + rule.stats.get("blocked", 0)
            item = QTreeWidgetItem([rule.name + (" (conflict)" if rule.id in in_conflict else ""), rule.kind,
                                    rule.scope_text(), source, "on" if rule.active else "off", str(used)])
            item.setData(0, Qt.ItemDataRole.UserRole, rule.id)
            item.setToolTip(0, f"{rule.description}\n{rule.exact()}\nBasis: {rule.basis}" if rule.basis else
                            f"{rule.description}\n{rule.exact()}")
            parent.addChild(item)
            if rule.id == selected:
                self.rule_tree.setCurrentItem(item)
        self.rule_tree.expandAll()
        for column in range(1, 6):
            self.rule_tree.resizeColumnToContents(column)

    def _rule_selected(self) -> None:
        rule = self._rules.get(self.current_rule())
        self.rule_detail.setText("" if rule is None else
                                 f"{rule.description} Version {rule.version}, changed {rule.updated}. Applied "
                                 f"{rule.stats.get('used', 0)} times, stopped {rule.stats.get('blocked', 0)} step(s), "
                                 f"found {rule.stats.get('found', 0)} problem(s)"
                                 + (f", last {rule.stats.get('last')}" if rule.stats.get("last") else "") + ".")

    # ----------------------------------------------------------------------------- Memory
    def _memory_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 6, 0, 0)
        layout.addWidget(_hint(text("memory_intro")))
        self.memory_empty = _hint(text("memory_empty"))
        layout.addWidget(self.memory_empty)
        self.memory_tree = QTreeWidget()
        self.memory_tree.setAccessibleName("Memory")
        self.memory_tree.setHeaderLabels(["Kind", "What", "Where", "From", "Date", "Used"])
        self.memory_tree.setRootIsDecorated(False)
        self.memory_tree.itemDoubleClicked.connect(lambda _i, _c: self.requested.emit("memory_edit", self.current_memory()))
        layout.addWidget(self.memory_tree, 1)
        row = FlowLayout()
        emit, current = self.requested.emit, self.current_memory
        for title, action in ((text("remember_this"), "memory_new"), ("Edit...", "memory_edit"),
                              ("Switch On / Off", "memory_toggle"), ("Forget", "memory_forget"),
                              ("Export...", "memory_export"), ("Import...", "memory_import")):
            row.addWidget(_button(title, action, emit, current))
        layout.addLayout(row)
        return page

    def current_memory(self) -> str:
        item = self.memory_tree.currentItem()
        return item.data(0, Qt.ItemDataRole.UserRole) or "" if item else ""

    def set_memory(self, memories) -> None:
        from vidu_memory import KIND_TITLES
        selected = self.current_memory()
        self._memories = {memory.id: memory for memory in memories}
        self.memory_tree.clear()
        sources = {"correction": "your correction", "remember": "you told it", "learn": "Learn profile",
                   "import": "imported"}
        for memory in sorted(memories, key=lambda m: (m.kind, m.text.casefold())):
            item = QTreeWidgetItem([KIND_TITLES.get(memory.kind, memory.kind), memory.text, memory.scope_text(),
                                    sources.get(memory.source, memory.source), memory.updated[:10],
                                    str(memory.uses) + ("" if memory.enabled else " (off)")])
            item.setData(0, Qt.ItemDataRole.UserRole, memory.id)
            item.setToolTip(1, memory.text)
            self.memory_tree.addTopLevelItem(item)
            if memory.id == selected:
                self.memory_tree.setCurrentItem(item)
        self.memory_empty.setVisible(not memories)
        for column in (0, 2, 3, 4, 5):
            self.memory_tree.resizeColumnToContents(column)

    # ----------------------------------------------------------------------------- Improving
    def _improving_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 6, 0, 0)
        layout.addWidget(_hint(text("improving_intro")))
        self.report = QTextBrowser()
        self.report.setAccessibleName("What's improving")
        layout.addWidget(self.report, 1)
        return page

    def set_improving(self, report: dict) -> None:
        videos = report.get("videos", [])
        if not videos and not report.get("rules_used") and not report.get("trial_tools"):
            self.report.setHtml(f"<p>{_esc(text('improving_empty'))}</p>")
            return
        parts = []
        if report.get("trend"):
            parts.append(f"<p><b>{_esc(report['trend'])}</b></p>")
        if videos:
            parts.append("<p><b>Your corrections per video</b></p><table cellpadding='3'><tr><th align='left'>Video"
                         "</th><th>Cuts</th><th>Captions</th><th>Graphics</th><th>Sound</th><th>All</th></tr>")
            for video in videos[-12:]:
                parts.append(f"<tr><td>{_esc(video.get('project') or video.get('goal'))} "
                             f"<span style='color:#888'>{_esc(video.get('time', '')[:10])}</span></td>"
                             f"<td align='center'>{video['cuts']}</td><td align='center'>{video['captions']}</td>"
                             f"<td align='center'>{video['graphics']}</td><td align='center'>{video['audio']}</td>"
                             f"<td align='center'>{video['total']}</td></tr>")
            parts.append("</table>")
        if report.get("rules_used"):
            parts.append("<p><b>Rules used most</b></p><ul>" + "".join(
                f"<li>{_esc(rule.name)}: applied {rule.stats.get('used', 0)}, stopped {rule.stats.get('blocked', 0)}, "
                f"found {rule.stats.get('found', 0)}</li>" for rule in report["rules_used"]) + "</ul>")
        if report.get("rules_unhelpful"):
            parts.append("<p><b>Rules that do not seem to help</b> (their problems keep coming back; the Inbox "
                         "suggests switching them off for you to decide)</p><ul>" + "".join(
                             f"<li>{_esc(rule.name)}</li>" for rule in report["rules_unhelpful"]) + "</ul>")
        if report.get("trial_tools"):
            parts.append("<p><b>New tools on trial</b> (proposed unticked until you use them)</p><ul>" + "".join(
                f"<li>{_esc(tool['title'])}: kept {tool['kept']}, unticked {tool['unticked']}</li>"
                for tool in report["trial_tools"]) + "</ul>")
        if report.get("memories_unused"):
            parts.append("<p><b>Memories never used</b> (after "
                         f"{report.get('runs', 0)} runs)</p><ul>" + "".join(
                             f"<li>{_esc(memory.text)}</li>" for memory in report["memories_unused"][:10]) + "</ul>")
        parts.append("<p style='color:#888'>Skills arrive with Phase C; they will be listed here when unused.</p>")
        self.report.setHtml("".join(parts))

    # ----------------------------------------------------------------------------- Why
    def _why_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 6, 0, 0)
        layout.addWidget(_hint(text("why_intro")))
        split = QSplitter(Qt.Orientation.Vertical)
        self.runs = QListWidget()
        self.runs.setAccessibleName("Runs")
        self.runs.currentItemChanged.connect(lambda item, _old: self._show_trace(
            item.data(Qt.ItemDataRole.UserRole) if item else ""))
        split.addWidget(self.runs)
        self.trace_view = QTextBrowser()
        self.trace_view.setAccessibleName("Why")
        split.addWidget(self.trace_view)
        split.setSizes([110, 300])
        layout.addWidget(split, 1)
        return page

    def set_traces(self, traces, rule_names: dict | None = None, memory_texts: dict | None = None) -> None:
        self._traces = {trace.id: trace for trace in traces}
        self._rule_names, self._memory_texts = rule_names or {}, memory_texts or {}
        self.runs.clear()
        if not traces:
            self.trace_view.setHtml(f"<p>{_esc(text('why_empty'))}</p>")
            return
        from auto_plan import GOALS
        for trace in reversed(traces):
            outcome = {"ready": "ready"}.get(trace.outcome, trace.outcome.replace("limit:", "stopped: "))
            item = QListWidgetItem(f"{trace.started}  {GOALS.get(trace.goal, (trace.goal,))[0]} with "
                                   f"{trace.provider or 'rules'} - {outcome}")
            item.setData(Qt.ItemDataRole.UserRole, trace.id)
            self.runs.addItem(item)
        self.runs.setCurrentRow(0)

    def _show_trace(self, trace_id: str) -> None:
        trace = self._traces.get(trace_id)
        if trace is None:
            self.trace_view.setHtml("")
            return
        names, texts = getattr(self, "_rule_names", {}), getattr(self, "_memory_texts", {})
        from auto_plan import GOALS
        goal = GOALS.get(trace.goal, (trace.goal,))[0]
        parts = [f"<p><b>{_esc(goal)}</b> with {_esc(trace.provider)} {_esc(trace.model)}: {_esc(trace.outcome)}"
                 f", {trace.rounds} fix round(s), {trace.tokens} tokens. {_esc(trace.note)}</p>"]
        if trace.rules_used:
            parts.append("<p><b>Rules that shaped it:</b> " + _esc(", ".join(names.get(r, r) for r in trace.rules_used))
                         + "</p>")
        if trace.memories_used:
            parts.append("<p><b>Memories used:</b> " + _esc("; ".join(texts.get(m, m) for m in trace.memories_used))
                         + "</p>")
        for step in trace.steps:
            parts.append(f"<p><b>{_esc(step.kind.title())}</b> - {_esc(step.title)} "
                         f"<span style='color:#888'>({step.seconds:.1f} s)</span></p><ul>")
            for command in step.commands[:40]:
                if "step" in command:
                    state = "ok" if command.get("ok") else _esc(command.get("error", ""))
                    parts.append(f"<li>step {command['step']} {_esc(command.get('cmd'))}: {state}</li>")
                else:
                    parts.append(f"<li>{_esc(command.get('cmd'))} {_esc(json.dumps(command.get('args', {}), ensure_ascii=False)[:160])}"
                                 f" - {_esc(command.get('reason', ''))}</li>")
            for line in step.observations[:20] + step.decisions[:20]:
                parts.append(f"<li>{_esc(line)}</li>")
            if step.rules:
                parts.append("<li>Rules: " + _esc(", ".join(names.get(r, r) for r in step.rules)) + "</li>")
            if step.memories:
                parts.append("<li>Memories: " + _esc("; ".join(texts.get(m, m) for m in step.memories)) + "</li>")
            parts.append("</ul>")
        self.trace_view.setHtml("".join(parts))


# ----------------------------------------------------------------------------- dialogs
class RuleDialog(QDialog):
    """New or edited rule: plain words, kind, scope, priority, the values of its action and its exact form."""

    def __init__(self, rule=None, goals: dict | None = None, parent=None, *, title: str = ""):
        super().__init__(parent)
        from rules_engine import AREAS, KINDS
        self.setWindowTitle(title or (f"{AGENT_NAME} - Edit Rule" if rule else f"{AGENT_NAME} - New Rule"))
        self.setMinimumWidth(520)
        self.rule = rule
        form = QFormLayout(self)
        self.name = QLineEdit(getattr(rule, "name", ""))
        self.description = QPlainTextEdit(getattr(rule, "description", ""))
        self.description.setMaximumHeight(70)
        self.kind = QComboBox()
        for kind in KINDS:
            self.kind.addItem(kind.title(), kind)
        self.kind.setCurrentIndex(max(0, list(KINDS).index(getattr(rule, "kind", "preference"))))
        self.area = QComboBox()
        for area in AREAS:
            self.area.addItem(area)
        self.area.setCurrentText(getattr(rule, "area", "Your rules"))
        self.scope = QComboBox()
        self.scope.addItem("All videos", ("all", ""))
        for key, value in (goals or {}).items():
            self.scope.addItem(f"Goal: {value[0]}", ("goal", key))
        scope = getattr(rule, "scope", {"type": "all"})
        for index in range(self.scope.count()):
            if self.scope.itemData(index) == (scope.get("type", "all"), scope.get("value", "")):
                self.scope.setCurrentIndex(index)
        self.priority = QSpinBox()
        self.priority.setRange(0, 100)
        self.priority.setValue(getattr(rule, "priority", 50))
        form.addRow("Name:", self.name)
        form.addRow("In plain words:", self.description)
        form.addRow("Kind:", self.kind)
        form.addRow("Area:", self.area)
        form.addRow("Applies to:", self.scope)
        form.addRow("Priority:", self.priority)
        self.values: dict[str, QDoubleSpinBox] = {}
        action = dict(getattr(rule, "action", {}) or {})
        for key, value in action.items():
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                box = QDoubleSpinBox()
                box.setRange(-1000.0, 100000.0)
                box.setDecimals(0 if isinstance(value, int) else 2)
                box.setValue(float(value))
                box.setAccessibleName(key)
                self.values[key] = box
                form.addRow(f"{key.replace('_', ' ')}:", box)
        self.exact = QPlainTextEdit(json.dumps(action, ensure_ascii=False, indent=1))
        self.exact.setMaximumHeight(90)
        self.exact.setToolTip("The exact form of the rule's action (advanced). The values above are written into it.")
        form.addRow("Exact form:", self.exact)
        self.error = QLabel("")
        self.error.setWordWrap(True)
        form.addRow(self.error)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def changes(self) -> dict:
        action = json.loads(self.exact.toPlainText() or "{}")
        if not isinstance(action, dict):
            raise ValueError("The exact form must be an object.")
        for key, box in self.values.items():
            original = (getattr(self.rule, "action", {}) or {}).get(key)
            action[key] = int(box.value()) if isinstance(original, int) else round(box.value(), 2)
        scope_type, value = self.scope.currentData()
        return {"name": self.name.text().strip(), "description": self.description.toPlainText().strip(),
                "kind": self.kind.currentData(), "area": self.area.currentText(), "priority": self.priority.value(),
                "scope": {"type": scope_type, **({"value": value} if value else {})}, "action": action}

    def _accept(self) -> None:
        try:
            from rules_engine import Rule, validate_rule
            validate_rule(Rule.from_dict({"id": "check", "source": "owner", **self.changes()}))
        except (ValueError, TypeError) as error:
            self.error.setText(str(error))
            return
        self.accept()


class MemoryDialog(QDialog):
    """Remember This... / edit a memory: what kind, the words, where it applies."""

    def __init__(self, memory=None, parent=None):
        super().__init__(parent)
        from vidu_memory import KIND_TITLES
        self.setWindowTitle(f"{AGENT_NAME} - {'Edit Memory' if memory else 'Remember This'}")
        self.setMinimumWidth(480)
        self.memory = memory
        form = QFormLayout(self)
        self.kind = QComboBox()
        for key, title in KIND_TITLES.items():
            self.kind.addItem(title, key)
        if memory is not None:
            self.kind.setCurrentIndex(list(KIND_TITLES).index(memory.kind))
        data = getattr(memory, "data", {}) or {}
        self.text = QLineEdit(getattr(memory, "text", ""))
        self.right = QLineEdit(data.get("right", data.get("name", "")))
        self.wrong = QLineEdit(", ".join(data.get("wrong", [])))
        self.title = QLineEdit(data.get("title", ""))
        self.scope = QComboBox()
        self.scope.addItem("Everywhere", "user")
        self.scope.addItem("This project only", "project")
        if memory is not None and memory.scope.get("type") == "project":
            self.scope.setCurrentIndex(1)
        form.addRow("Kind:", self.kind)
        form.addRow("In plain words:", self.text)
        form.addRow("Right spelling / name:", self.right)
        form.addRow("Wrong spellings (comma between):", self.wrong)
        form.addRow("Title (for lower thirds):", self.title)
        form.addRow("Applies:", self.scope)
        self.error = QLabel("")
        self.error.setWordWrap(True)
        form.addRow(self.error)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)
        self.kind.currentIndexChanged.connect(self._kind_changed)
        self._kind_changed()

    def _kind_changed(self) -> None:
        kind = self.kind.currentData()
        for widget in (self.right, self.wrong):
            widget.setEnabled(kind in ("spelling", "person") if widget is self.right else kind == "spelling")
        self.title.setEnabled(kind == "person")

    def values(self, project_id: str = "") -> dict:
        from vidu_memory import spelling_text
        kind = self.kind.currentData()
        data = {}
        words = self.text.text().strip()
        if kind == "spelling":
            wrong = [item.strip() for item in self.wrong.text().split(",") if item.strip()]
            data = {"right": self.right.text().strip(), "wrong": wrong}
            words = words or spelling_text(wrong, data["right"])
        elif kind == "person":
            data = {"name": self.right.text().strip(), "title": self.title.text().strip()}
            words = words or f"{data['name']}" + (f" - {data['title']}" if data["title"] else "")
        scope = {"type": "project", "value": project_id} if self.scope.currentData() == "project" and project_id \
            else {"type": "user"}
        return {"kind": kind, "text": words, "data": data, "scope": scope}

    def _accept(self) -> None:
        try:
            from vidu_memory import Memory, validate_memory
            validate_memory(Memory.from_dict({"id": "check", "source": "remember", **self.values("check")}))
        except (ValueError, TypeError) as error:
            self.error.setText(str(error))
            return
        self.accept()


class HistoryDialog(QDialog):
    """A rule's versions; one can be brought back (rollback) as the newest version."""

    def __init__(self, rule, versions, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"{AGENT_NAME} - History of '{rule.name}'")
        self.setMinimumWidth(560)
        layout = QVBoxLayout(self)
        layout.addWidget(_hint(f"Now: version {rule.version} ({rule.updated}). Choose an older version to bring it "
                               "back; the history keeps every version."))
        self.list = QListWidget()
        self.list.setAccessibleName("Versions")
        for version in reversed(versions):
            item = QListWidgetItem(f"Version {version.version}, {version.updated}: {version.name} - {version.status} - "
                                   f"{version.exact()}")
            item.setData(Qt.ItemDataRole.UserRole, version.version)
            self.list.addItem(item)
        layout.addWidget(self.list, 1)
        buttons = QDialogButtonBox()
        self.rollback = buttons.addButton("Roll Back to This Version", QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.addButton(QDialogButtonBox.StandardButton.Close)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        self.rollback.setEnabled(bool(versions))
        layout.addWidget(buttons)

    def chosen(self) -> int | None:
        item = self.list.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None


__all__ = ["HistoryDialog", "MemoryDialog", "RuleDialog", "TABS", "ViduPanel"]
