"""The window side of Vidu (order of work step 10, Phase A): the owner's rules, memory, suggestions and traces wired
into Cutroom's window.

  - The Vidu panel (vidu_panel.py) shows and asks; this controller carries the requests out, through the rule.* and
    memory.* commands (logged like every command).
  - Every Auto Edit run gets its context here (context): the effective rules for the goal, the relevant memories,
    the Brand Kit; afterwards the run is recorded (record_run): its trace beside the project (the Why tab), a line in
    the run log, rule statistics and memory uses.
  - Corrections teach Vidu only with the owner's approval: a caption or title edit that changes a name's spelling
    puts a "Remember?" card in the Inbox (never a pop-up); the corrections after an Auto Edit carry their project,
    time and a before / after picture as evidence.
  - New suggestions are announced once, after a review, in the status bar (at most a few per session).
  - Runs pause while the timeline plays (resume_event).
  - His Nafay 3D skills (decision 84): chat words that ask for a faceless Short, clips from a stream or a long
    video, or the AI Video Editor by name (edit_brief.skill_route) run that skill in the background
    (skill_runner.run_route); its steps show in the chat, "stop" ends it, and the finished videos come in as new
    sequences with "What Vidu used" and the posting note. Auto Edit > Vidu Skills starts them from the menu.
"""

from __future__ import annotations

import threading
import time
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QTimer
from PySide6.QtWidgets import QFileDialog, QMessageBox

import command_layer
from vidu import AGENT_NAME, text


class ViduController(QObject):
    def __init__(self, window, learning=None, tools=None):
        super().__init__(window)
        from agent_runtime import TraceStore
        from project import Editor
        from vidu_commands import ViduData
        self.window = window
        self.data = ViduData(window.data_dir, learning=learning, tools=tools)
        # The window's data for its own editor (editor.vidu) and, while the window is open, for editors made without
        # it (Editor.vidu_default); when the window closes it puts back the one before it (main_window.
        # release_defaults), also when two windows (the Self-Test's interface pass) close in either order.
        from main_window import hold_default
        window.editor.vidu = self.data
        hold_default(window, Editor, "vidu_default", self.data)
        self.traces = TraceStore(window.data_dir, getattr(window, "project_path", None))
        self.panel = None
        self.chat = None        # The Vidu chat (vidu_chat.ViduChat) inside the panel, once it is built.
        self.chat_watch = None  # Its EditWatcher: follows one Complete Edit and tells the chat how it went.
        # Decision 83 (20 Nov 2026): after the chat's edit is applied, Claude watches it (review_loop.Review, up to 3
        # rounds of fixes) and the chat says "What Vidu used"; until then the chat's edit counts as working.
        self.review = None
        self._review_journal = None  # save(review) into the reviewed edit's journal folder (_journal_of)
        self._after_edit = None  # (plan, chosen, trace) of the chat's applied edit until "What Vidu used" is said.
        self.last_used: list[str] = []  # The last "What Vidu used" lines (the overnight report reads them).
        self.resume_event = threading.Event()
        self.resume_event.set()
        self.evidence = Path(window.data_dir) / "vidu" / "evidence"
        self._card_previews: dict[str, dict] = {}
        self._panel_quick = None   # The panel's quick commands (the chat's first try after his skills).
        # His Nafay 3D skills (decision 84; skill_runner): one run at a time in the background, from the chat's words
        # or the Auto Edit > Vidu Skills menu; the finished videos come in as new sequences.
        self.skill_job = None
        self._skill_route = None
        self._skill_line = None    # The chat's last progress line of the run (replaced by the next one).
        command_layer.add_listener(self._command_done)

    def shutdown(self) -> None:
        command_layer.remove_listener(self._command_done)  # Editor.vidu_default: put back by the window's close.
        self.resume_event.set()
        job = self.skill_job
        if job is not None:  # Claude Code and its tools end with the window (the job's thread must end first).
            job.cancel()
            try:
                job.blockSignals(True)
                job.wait(30000)
            except RuntimeError:  # Its thread already ended (the videos were waiting for an edit to finish).
                pass

    # ----------------------------------------------------------------------------- the panel
    def attach(self, panel) -> None:
        self.panel = panel
        panel.requested.connect(self.handle)
        if getattr(panel, "chat", None) is not None:
            self.attach_chat(panel.chat)
        self.refresh()

    # ----------------------------------------------------------------------------- the chat (decision 69)
    def attach_chat(self, chat) -> None:
        """The Vidu chat (vidu_chat.py): its words start Complete Edit; the job's progress, the end and What
        Changed and Why come back to it."""
        from vidu_chat import EditWatcher
        auto = getattr(self.window, "auto_edit", None)
        self.chat = chat
        chat.data_dir = Path(self.window.data_dir)
        chat.settings = getattr(auto, "settings", None)
        chat.refresh_engines()
        self._panel_quick = getattr(self.panel, "quick_reply", None)
        chat.set_callbacks(start=self.chat_start, explain=lambda: self.window.auto_edit.what_changed(),
                           quick=self._chat_quick)
        self.chat_watch = EditWatcher(
            chat, busy=lambda: (auto is not None and (auto.job is not None or auto._complete_job is not None))
            or self.reviewing(),
            status=lambda: self.window.statusBar().currentMessage(),
            marker=lambda: getattr(auto, "last_change", None), parent=self)
        if auto is not None:
            auto._reports.changed.connect(self.chat_watch.progress)  # The worker's progress words.
        self.window.statusBar().messageChanged.connect(self.chat_watch.progress)
        self._chat_target()

    def chat_start(self, request) -> None:
        """The chat's Send: the words become this kind of video's instruction and Complete Edit starts for the
        goal they name (Polish when none), with no start question (decision 70): the AI chosen in the chat answers
        the video's mode and Vidu decides the finish (AutoEditController._chat_edit)."""
        from auto_plan import GOALS
        controller = getattr(self.window, "auto_edit", None)
        if controller is None:
            raise ValueError("Auto Edit is not available in this window, so the words were not used.")
        if controller.job is not None:
            raise ValueError("Auto Edit is already working; wait for it to finish.")
        self._keep_guideline(request.said)
        self.chat_watch.begin()
        controller.complete_edit(request.goal if request.goal in GOALS else "polish", words=request.words,
                                 engine=request.engine)
        self.chat_watch.started()

    def _keep_guideline(self, said: str) -> None:
        """A line that points out a mistake ("the title is too small", "galat", "never ...") is kept as a guideline
        in Vidu's memory, which every later plan and design reads, so the mistake is not made again (the owner,
        17 Nov 2026)."""
        import vidu_chat
        if not vidu_chat.is_correction(said):
            return
        try:
            memory = self.data.memory.add({"id": "", "kind": "dislike", "tags": ["guideline"],
                                           "source": "correction", "text": vidu_chat.guideline_text(said)})
        except (OSError, ValueError) as error:  # The edit still runs; the chat says the guideline was not kept.
            if self.chat is not None:
                self.chat.add("vidu", f"I could not keep this as a guideline ({error}).", kind="failed")
            return
        if self.chat is not None:
            self.chat.add("vidu", f"Kept as a guideline - I will not do this again: \"{said}\". "
                                  f"(Vidu > Memory lists it as {memory.id}.)")

    # ----------------------------------------------------------------------------- his skills (decision 84)
    def _chat_quick(self, said: str):
        """The chat's first try: words that ask for one of his skills ("make a faceless short about ...", "make
        clips from this stream <link>", "is lambi video se shorts nikalo") start that skill; "stop" while one runs
        ends it. Anything else goes on to the panel's quick commands, then to the normal edit. Returns the reply,
        or None when the words are for the edit."""
        import edit_brief
        if self.skill_running() and edit_brief.is_skill_stop(said):
            return self.cancel_skill()
        route = edit_brief.skill_route(said)
        if route is not None:
            try:
                return self.start_skill(route)
            except ValueError as error:
                return f"{edit_brief.describe_skill(route).split('. ')[0]}. Not started: {error}"
        quick = self._panel_quick
        return quick(said) if callable(quick) else None

    def skill_running(self) -> bool:
        return self.skill_job is not None

    def timeline_video(self) -> Path | None:
        """The video on the open sequence: the file of its longest video clip's source (None when there is none)."""
        project = self.window.editor.project
        best, longest = None, -1
        for clip in getattr(project, "clips", None) or ():
            try:
                source = project.source(clip.source_id)
            except (KeyError, ValueError, AttributeError):
                continue
            if getattr(source, "media_type", "") != "Video" or not getattr(source, "path", ""):
                continue
            if int(getattr(clip, "duration_ms", 0) or 0) > longest:
                best, longest = Path(source.path), int(getattr(clip, "duration_ms", 0) or 0)
        return best

    def start_skill(self, route) -> str:
        """Run ``route`` (edit_brief.SkillRoute) through skill_runner as a background job: its steps as progress
        lines in the chat (and the status bar), "stop" or Auto Edit > Vidu Skills > Stop the Skill Run cancels, and
        the finished videos come in as new sequences (one undo step). Returns the sentence that says what starts."""
        import edit_brief
        from background_jobs import Job
        if self.skill_job is not None:
            raise ValueError(f"your {self._skill_route.title} skill is still running; say \"stop\" to end it first")
        video = None
        if route.this_video or (route.skill == "ai-video-editor" and not route.files):
            video = self.timeline_video()
            if video is None:
                raise ValueError("there is no video on the timeline; give a link or a video file")
        data_dir, policy = Path(self.window.data_dir), getattr(self.window, "content_policy", None)

        def work(cancel, report):
            import skill_runner
            from media_engine import probe_media
            result = skill_runner.run_route(route, data_dir=data_dir, video=video, progress=report, cancel=cancel)
            probes = {}
            for path in result.files:  # The content check and the probe here, off the window's thread.
                report(f"Checking {Path(path).name}...")
                if policy is not None:
                    policy.check_file(path, media_type="Video")
                probes[str(path)] = probe_media(path)
            return result, probes
        job = Job(work, self)
        job.note.connect(self._skill_progress)
        job.succeeded.connect(self._skill_done)
        job.failed.connect(self._skill_failed)
        job.cancelled.connect(self._skill_cancelled)
        job.finished.connect(job.deleteLater)
        self.skill_job, self._skill_route, self._skill_line = job, route, None
        job.start()
        sentence = edit_brief.describe_skill(route)
        self.window.statusBar().showMessage(f"{AGENT_NAME}: {sentence}")
        return (f"{sentence} Claude Code runs it on your Claude plan; it can take a while (the first run also sets "
                "the skill up). Say \"stop\" to end it.")

    def cancel_skill(self) -> str:
        """Stop the running skill (its whole process tree ends); nothing is added."""
        if self.skill_job is None:
            return "No skill is running."
        self.skill_job.cancel()
        return f"Stopping your {self._skill_route.title} skill..."

    def _skill_progress(self, line: str) -> None:
        line = " ".join(str(line or "").split())
        if not line or self._skill_route is None:
            return
        words = f"{self._skill_route.title}: {line}"
        self.window.statusBar().showMessage(f"{AGENT_NAME} - {words}")
        chat = self.chat
        if chat is None:
            return
        # One line that moves on, as the edit's own progress does (vidu_chat.edit_progress).
        self._skill_line = chat.replace_progress(self._skill_line, words)

    def _skill_finished(self) -> object:
        route, self.skill_job, self._skill_route, self._skill_line = self._skill_route, None, None, None
        return route

    def _skill_said(self, text: str, kind: str = "") -> None:
        if self.chat is not None:
            self.chat.add("vidu", text, kind=kind)
        else:
            self.window.statusBar().showMessage(f"{AGENT_NAME}: {text.splitlines()[0]}")

    def _skill_failed(self, message: str) -> None:
        route = self._skill_finished()
        title = getattr(route, "title", "The")
        self._skill_said(f"Your {title} skill stopped: {message}", kind="failed")
        self.window.statusBar().showMessage(f"{AGENT_NAME}: the {title} skill did not finish. Nothing was added.")

    def _skill_cancelled(self) -> None:
        route = self._skill_finished()
        self._skill_said(f"Stopped your {getattr(route, 'title', 'running')} skill. Nothing was added.")
        self.window.statusBar().showMessage(f"{AGENT_NAME}: the skill was stopped. Nothing was added.")

    def _skill_done(self, payload, *, waited: bool = False) -> None:
        """The skill's videos into the open project as new sequences - after an edit that runs now has finished
        (a new sequence switches the timeline) - then "What Vidu used" and his POSTING.md in the chat."""
        import skill_runner
        auto = getattr(self.window, "auto_edit", None)
        if auto is not None and (auto.job is not None or auto._complete_job is not None):
            if not waited:
                self._skill_said("The videos are ready; they come in when the edit that runs now has finished.")
            QTimer.singleShot(1000, self, lambda: self._skill_done(payload, waited=True))
            return
        route = self._skill_finished()
        result, probes = payload

        def probe(path):
            from media_engine import probe_media
            return probes.get(str(path)) or probe_media(path)
        editor = self.window.editor
        revision, clips_before = editor.revision, len(editor.project.clips)
        try:
            skill_runner.import_result(editor, result, policy=getattr(self.window, "content_policy", None),
                                       probe=probe)
        except (ValueError, OSError, RuntimeError) as error:
            self._skill_said(f"Your {route.title} skill made {', '.join(path.name for path in result.files)}, but "
                             f"it could not come in: {error}. The files are in {result.job}.", kind="failed")
            return
        after = getattr(self.window, "_after_edit", None)
        if callable(after):
            after(revision, clips_before)
        made = result.imported
        if made:
            done = (f"Done. {len(made)} new sequence{'s' if len(made) != 1 else ''}: {', '.join(made)}. The timeline "
                    "shows the last one; Ctrl+Z takes them out again.")
        else:
            done = "I finished, but no video came in (the content check kept them out)."
        self._skill_said(done, kind="done" if made else "")
        self.last_used = result.used_lines()
        self._skill_said("\n".join(self.last_used))
        for extra in result.extras:
            if extra.name.lower() == "posting.md":
                try:
                    text = extra.read_text(encoding="utf-8").strip()
                except (OSError, UnicodeDecodeError):
                    continue
                if text:
                    self._skill_said(f"{extra.name} (the posting note, also in {extra.parent}):\n{text[:6000]}")
        self.window.statusBar().showMessage(f"{AGENT_NAME}: {done}")

    def menu_skill(self, skill: str) -> None:
        """Auto Edit > Vidu Skills: one of his three skills, its words asked in a small box (Cancel: nothing)."""
        import edit_brief
        from PySide6.QtWidgets import QInputDialog
        questions = {
            "faceless-shorts": ("What is the Short about? (You may add a style - deep-dive, night-file, inside-out, "
                                "stick-story, paper-atlas, tall-tale - or a length.)"),
            "stream-clips": ("The link(s) of the stream or long video, or a topic to find streams for. Leave it empty "
                             "for the video on the timeline. You may add how many clips."),
            "ai-video-editor": ("Your wishes for the edit (style, captions, pace). The video on the timeline is "
                                "edited; it comes back as a new sequence."),
        }
        title = f"{AGENT_NAME} - {edit_brief.SKILL_TITLES[skill]} (Nafay 3D)"
        words, accepted = QInputDialog.getText(self.window, title, questions[skill])
        if not accepted:
            return
        words = " ".join(words.split())
        if skill == "faceless-shorts" and not words:
            return
        route = edit_brief.skill_details(skill, words)
        if skill == "stream-clips" and not words:
            route.this_video = True
        self.show("inbox")
        try:
            sentence = self.start_skill(route)
        except ValueError as error:
            self.window._error(title, f"The skill was not started: {error}.")
            return
        if self.chat is not None:
            self.chat.add("vidu", sentence)

    def _chat_target(self) -> None:
        if self.chat is not None:
            project = self.window.editor.project
            path = getattr(self.window, "project_path", None)
            self.chat.set_target(project.id, Path(path).stem if path else project.name, project.sequence_name)

    def show_chat(self, goal: str = "") -> None:
        """Auto Edit > Complete Edit... and the Auto Edit panel's Complete Edit button (Vidu and Complete Edit are
        one): the Vidu panel, the cursor in the chat's box; ``goal`` (the panel's goal list) puts that goal's words
        in the box to send or change."""
        from auto_plan import GOALS
        self.show("inbox")
        if self.chat is not None:
            if goal in GOALS and not self.chat.input.toPlainText().strip():
                self.chat.input.setPlainText(f"{GOALS[goal][0]}: ")
            self.chat.focus_input()

    def refresh(self) -> None:
        try:
            data = self.data
            inbox = data.suggestions.inbox()
            # The Auto Edit panel's button shows the count - only if that panel exists (never built just for this).
            workspaces = getattr(self.window, "workspaces", None)
            auto_edit_panel = workspaces.built("auto_edit") if workspaces is not None else None
            if auto_edit_panel is not None and hasattr(auto_edit_panel, "set_inbox_count"):
                auto_edit_panel.set_inbox_count(len(inbox))
            panel = self.panel
            if panel is None:
                return
            self._chat_target()
            panel.set_inbox(inbox)
            rules = data.rules.rules()
            panel.set_rules(rules, data.rules.conflicts(rules))
            memories = data.memory.items()
            panel.set_memory(memories)
            from vidu_suggestions import improving
            panel.set_improving(improving(data.learning, data.rules, data.memory, data.tools, data.runs))
            panel.set_traces(self.traces.traces(), {rule.id: rule.name for rule in rules},
                             {memory.id: memory.text for memory in memories})
        except (OSError, ValueError, RuntimeError) as error:
            self.window.statusBar().showMessage(f"{AGENT_NAME}: {error}")

    def handle(self, action: str, argument: str = "") -> None:
        handlers = {
            "card": self._show_card, "approve": self._approve, "edit_approve": self._edit_approve,
            "reject": self._reject, "later": self._later, "rule_new": self._rule_new, "rule_edit": self._rule_edit,
            "rule_toggle": self._rule_toggle, "rule_delete": self._rule_delete, "rule_history": self._rule_history,
            "rule_restore": self._rule_restore, "memory_new": self._memory_new, "memory_edit": self._memory_edit,
            "memory_toggle": self._memory_toggle, "memory_forget": self._memory_forget,
            "memory_export": self._memory_export, "memory_import": self._memory_import, "tab": lambda _name: None,
            "ask": self._ask,
        }
        handler = handlers.get(action)
        if handler is None:
            return
        try:
            handler(argument)
        except ValueError as error:
            self.window._error(AGENT_NAME, str(error))
        self.refresh()

    def _ask(self, words: str) -> None:
        """Typed words no quick command understood (vidu_panel: requested("ask", words)) go on to the edit brain:
        they become this kind of video's instruction and Complete Edit starts, its start question showing them for
        the owner to confirm (architecture audit, 17 Nov 2026: the words went nowhere - no handler)."""
        words = " ".join(str(words or "").split())
        if not words:
            return
        if self.chat is not None:  # The chat is the one place the words go (decision 69).
            self.chat.send(words)
            return
        controller = getattr(self.window, "auto_edit", None)
        if controller is None:
            raise ValueError("Auto Edit is not available in this window, so the words were not used.")
        self.window.statusBar().showMessage(f"{AGENT_NAME}: Complete Edit with your words: \"{words}\".")
        controller.complete_edit("polish", words=words, engine=controller.settings.choice("plan")["provider"])

    def show(self, tab: str = "inbox") -> None:
        """Window > Vidu (and Auto Edit's Vidu Panel button): the panel, on a tab."""
        workspaces = getattr(self.window, "workspaces", None)
        dock = workspaces.dock("vidu") if workspaces is not None and "vidu" in workspaces.docks else None
        if dock is not None:
            workspaces.build("vidu")  # A panel built when first shown (add_lazy_panel): attach() runs inside.
            dock.show()
            dock.raise_()
        if self.panel is not None:
            self.panel.show_tab(tab)
        self.refresh()

    # ----- inbox
    def _card(self, card_id: str):
        return next((card for card in self.data.suggestions.inbox() if card.id == card_id), None)

    def _show_card(self, card_id: str) -> None:
        card = self._card(card_id)
        if card is None or self.panel is None:
            return
        preview = self._card_previews.get(card_id)
        if preview is None:
            preview = self.data.suggestions.preview(card, self.window.editor.project,
                                                    latest_steps=self._latest_steps(card))
            self._card_previews[card_id] = preview
        self.panel.show_card(card, preview)

    def _latest_steps(self, card) -> list:
        goal = (card.proposal.get("scope") or {}).get("value", "")
        for trace in reversed(self.traces.traces()):
            if trace.goal == goal:
                plan_steps = next((step for step in trace.steps if step.kind in ("plan", "fix") and step.commands), None)
                if plan_steps is not None:
                    return [{"cmd": item.get("cmd"), "at_ms": (item.get("args") or {}).get("start_ms", 0),
                             "reason": item.get("reason", "")} for item in plan_steps.commands]
        return []

    def _approve(self, card_id: str, edited: dict | None = None) -> None:
        card = self._card(card_id)
        if card is None:
            return
        with command_layer.source(self.window.editor, "ui"):
            stored = self.window.editor.rule_approve(card_id, edited)
        what = "remembered" if card.target == "memory" else "switched off" if card.target == "retire" else "a rule now"
        self.window.statusBar().showMessage(f"{AGENT_NAME}: '{card.plain_rule()[:80]}' is {what} ({stored}).")

    def _edit_approve(self, card_id: str) -> None:
        card = self._card(card_id)
        if card is None:
            return
        if card.target == "memory":
            from vidu_memory import Memory
            from vidu_panel import MemoryDialog
            dialog = MemoryDialog(Memory.from_dict({**card.proposal, "id": "draft"}), self.window)
            if dialog.exec():
                self._approve(card_id, dialog.values(self.window.editor.project.id))
            return
        if card.target == "retire":
            self._approve(card_id)
            return
        from auto_plan import GOALS
        from rules_engine import Rule
        from vidu_panel import RuleDialog
        dialog = RuleDialog(Rule.from_dict({"id": "draft", **card.proposal}), GOALS, self.window,
                            title=f"{AGENT_NAME} - Edit and Approve")
        if dialog.exec():
            self._approve(card_id, dialog.changes())

    def _reject(self, card_id: str) -> None:
        card = self._card(card_id)
        if card is not None:
            self.data.suggestions.reject(card)
            self.window.statusBar().showMessage(f"{AGENT_NAME} will not suggest this again unless the evidence grows "
                                                "much stronger.")

    def _later(self, card_id: str) -> None:
        card = self._card(card_id)
        if card is not None:
            self.data.suggestions.later(card)

    # ----- rules (each change runs as a rule.* command)
    def _run(self, method: str, *args, **kwargs):
        editor = self.window.editor
        with command_layer.source(editor, "ui"):
            return getattr(editor, method)(*args, **kwargs)

    def _rule_new(self, _argument: str = "") -> None:
        from auto_plan import GOALS
        from vidu_panel import RuleDialog
        dialog = RuleDialog(None, GOALS, self.window)
        if dialog.exec():
            values = dialog.changes()
            self._run("rule_create", values["name"], values["description"], values["kind"], values["action"],
                      values["scope"], values["area"], values["priority"])

    def _rule_edit(self, rule_id: str) -> None:
        if not rule_id:
            return
        from auto_plan import GOALS
        from vidu_panel import RuleDialog
        dialog = RuleDialog(self.data.rules.get(rule_id), GOALS, self.window)
        if dialog.exec():
            self._run("rule_update", rule_id, dialog.changes())

    def _rule_toggle(self, rule_id: str) -> None:
        if rule_id:
            rule = self.data.rules.get(rule_id)
            self._run("rule_disable", rule_id, rule.active)

    def _rule_delete(self, rule_id: str) -> None:
        if not rule_id:
            return
        rule = self.data.rules.get(rule_id)
        answer = QMessageBox.question(self.window, AGENT_NAME, f"Delete the rule '{rule.name}'? Restore Deleted... "
                                      "brings it back.", QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if answer == QMessageBox.StandardButton.Yes:
            self._run("rule_delete", rule_id)

    def _rule_history(self, rule_id: str) -> None:
        if not rule_id:
            return
        from vidu_panel import HistoryDialog
        rule = self.data.rules.get(rule_id)
        dialog = HistoryDialog(rule, self.data.rules.history(rule_id), self.window)
        if dialog.exec() and dialog.chosen() is not None:
            older = next(item for item in self.data.rules.history(rule_id) if item.version == dialog.chosen())
            self._run("rule_update", rule_id, {key: getattr(older, key) for key in
                                               ("name", "description", "kind", "area", "scope", "condition", "action",
                                                "priority", "status")})

    def _rule_restore(self, _argument: str = "") -> None:
        from PySide6.QtWidgets import QInputDialog
        deleted = self.data.rules.deleted()
        if not deleted:
            self.window.statusBar().showMessage(f"{AGENT_NAME}: no deleted rules.")
            return
        names = [f"{rule.name} ({rule.id})" for rule in deleted]
        chosen, accepted = QInputDialog.getItem(self.window, f"{AGENT_NAME} - Restore a Rule", "Deleted rule:", names,
                                                0, False)
        if accepted:
            self.data.rules.restore(deleted[names.index(chosen)].id)

    # ----- memory
    def _memory_new(self, _argument: str = "") -> None:
        from vidu_panel import MemoryDialog
        dialog = MemoryDialog(None, self.window)
        if dialog.exec():
            values = dialog.values(self.window.editor.project.id)
            self._run("memory_remember", values["text"], values["kind"], values["data"], [],
                      values["scope"]["type"] == "project")

    def _memory_edit(self, memory_id: str) -> None:
        if not memory_id:
            return
        from vidu_panel import MemoryDialog
        dialog = MemoryDialog(self.data.memory.get(memory_id), self.window)
        if dialog.exec():
            self.data.memory.update(memory_id, dialog.values(self.window.editor.project.id))

    def _memory_toggle(self, memory_id: str) -> None:
        if memory_id:
            memory = self.data.memory.get(memory_id)
            self.data.memory.update(memory_id, {"enabled": not memory.enabled})

    def _memory_forget(self, memory_id: str) -> None:
        if memory_id:
            self._run("memory_forget", memory_id)

    def _memory_export(self, _argument: str = "") -> None:
        from main_window import DIALOG_OPTIONS
        path, _filter = QFileDialog.getSaveFileName(self.window, f"Export {AGENT_NAME}'s Memory",
                                                    f"{AGENT_NAME} memory.json", "Memory (*.json)",
                                                    options=DIALOG_OPTIONS)
        if path:
            count = self.data.memory.export(path)
            self.window.statusBar().showMessage(f"{count} memories exported to {path} (a file on this PC).")

    def _memory_import(self, _argument: str = "") -> None:
        from main_window import DIALOG_OPTIONS
        path, _filter = QFileDialog.getOpenFileName(self.window, f"Import {AGENT_NAME}'s Memory", "",
                                                    "Memory (*.json)", options=DIALOG_OPTIONS)
        if path:
            count = self.data.memory.import_(path)
            self.window.statusBar().showMessage(f"{count} memories imported.")

    # ----------------------------------------------------------------------------- runs
    def context(self, goal: str, placeholders: dict, known, extra: str = "", max_transcript: int = 24000,
                project=None, provider=None):
        """What a run of ``goal`` is given: the effective rules, the relevant memories, the Brand Kit (for the open
        project, or ``project``, a watched file's) and the skills for the goal (within the budget of ``provider``'s
        kind: skills.budget_for; the smaller one when it is not given)."""
        from agent_runtime import Context
        from auto_plan import GOALS, timeline_transcript
        project = project if project is not None else self.window.editor.project
        kit = placeholders.get("brand_kit")
        aspect = "vertical" if project.height > project.width else "landscape"
        rules = self.data.rules.effective(goal=goal, brand_kit=(kit or {}).get("id", ""), aspect=aspect)
        words, _short = timeline_transcript(project, max_chars=6000)
        query = f"{GOALS[goal][0]} {GOALS[goal][1]} {project.name} {words}"
        memories = self.data.memory.relevant(query, tags=(goal, *GOALS[goal][2]), project_id=project.id)
        # The loudness rule needs an audio measurement of the mix (a render of the sound): only for Polish, the
        # goal that sets levels, so other goals are not slowed down by it.
        measure = measure_mix if "audio" in GOALS[goal][2] else None
        skills_text, listed, skills_for, avoid = self._skills(goal, project, provider)
        return Context(rules=rules, memories=memories, memory_store=self.data.memory, placeholders=placeholders,
                       known=known, extra=extra, max_transcript=max_transcript, brand_kit=kit, project_id=project.id,
                       measure_loudness=measure, vision_store=getattr(self.window, "vision", None),
                       skills_text=skills_text, skills=listed, skills_for=skills_for, skills_avoid=avoid,
                       style_dna=self._style_dna(listed))

    def _style_dna(self, listed) -> dict | None:
        """The Style DNA of the learned style an enabled skill of this run was made from (Learn > Use with Auto
        Edit: skills.from_style_profile, id "style-<name>"), for the craft checks' pace - the first such skill in the
        list's order. None without one (architecture audit, 17 Nov 2026: Context.style_dna was never set)."""
        ids = [str(entry.get("id", "")) for entry in listed or () if str(entry.get("id", "")).startswith("style-")]
        store_of = getattr(self.window, "_style_store", None)
        if not ids or store_of is None:
            return None
        try:
            import skills
            store = store_of()
            names = {f"style-{skills._slug(name.strip()[:60])}": name for name in store.names()}
            for ident in ids:
                if ident in names:
                    return store.style_dna(names[ident])
        except (OSError, ValueError, KeyError, ImportError) as error:
            self.window.statusBar().showMessage(f"{AGENT_NAME}: the style's pace could not be read ({error}).")
        return None

    def _skills(self, goal: str, project, provider) -> tuple[str, list, object, list]:
        """(the Skills section of the prompt, the enabled skills for the goal - [{"id", "name", "description",
        "loaded"}] best first -, chosen ids -> (the section with only those loaded, the commands they avoid), the
        commands the loaded skills avoid) from the window's skill library (skills.for_plan); nothing when the
        window has no library or the skills module is not there."""
        try:
            import skills
        except ImportError:
            return "", [], None, []
        store = getattr(self.window, "skill_store", None)
        store = store() if callable(store) else store
        if store is None:
            return "", [], None, []
        budget = skills.budget_for(provider) if provider is not None else skills.LOCAL_BUDGET
        try:
            selection = skills.for_plan(goal, store, budget_chars=budget, project=project)
            known = {skill.id: skill for skill in store.enabled(goal)}
        except (OSError, ValueError) as error:  # A plan goes on without them (this may run on a worker thread).
            import logging
            logging.getLogger("cutroom").warning("The skills could not be read for a plan: %s", error)
            return "", [], None, []
        listed = [{"id": ident, "name": known[ident].name if ident in known else ident,
                   "description": known[ident].description if ident in known else "",
                   "loaded": ident in selection.loaded} for ident in selection.listed]

        def load(chosen) -> tuple[str, list]:
            picked = skills.for_plan(goal, store, budget_chars=budget, project=project, chosen=list(chosen))
            return picked.text, list(picked.avoid)
        return selection.text, listed, load, list(selection.avoid)

    def record_run(self, plan, trace) -> None:
        """A finished run: the trace beside the project, the run log, rule statistics, memory uses."""
        from agent_runtime import rule_uses
        try:
            self.traces.project_path = getattr(self.window, "project_path", None)
            self.traces.append(trace)
            project = self.window.editor.project
            self.data.runs.append({"type": "run", "run": trace.id, "goal": trace.goal, "provider": trace.provider,
                                   "project": project.name, "project_id": project.id, "outcome": trace.outcome,
                                   "rounds": trace.rounds, "tokens": trace.tokens, "findings": trace.findings,
                                   "examples": trace.examples, "steps": len(plan.steps)})
            self.data.rules.record_use(rule_uses(trace))
            self.data.memory.record_use(trace.memories_used)
        except OSError as error:
            self.window.statusBar().showMessage(f"{AGENT_NAME} could not record the run: {error}")
        self.refresh()

    def record_applied(self, trace, chosen: list[int]) -> None:
        if trace is None:
            return
        try:
            trace.applied = list(chosen)
            self.traces.update(trace)
            self.data.runs.mark_applied(trace.id, len(chosen))
        except OSError:
            pass
        self._review_after(trace, chosen)

    # ----------------------------------------------------------------------------- the review (decision 83)
    def reviewing(self) -> bool:
        """Whether the chat's applied edit is still being reviewed (or "What Vidu used" is not said yet)."""
        return self._after_edit is not None

    def _review_after(self, trace, chosen: list[int]) -> None:
        """The chat's edit is on the timeline: Claude watches a preview of it and orders fixes, up to 3 rounds
        (review_loop.Review; each round's fixes checked on a copy and applied as one undo step after a recovery
        checkpoint, by Auto Edit's apply_now); then the chat says "What Vidu used". Only for the edit the chat
        follows (an edit started elsewhere, and the review's own fixes, are not reviewed)."""
        if self.chat is None or self.chat_watch is None or not self.chat_watch.watching or self.reviewing():
            return
        import review_loop
        auto = getattr(self.window, "auto_edit", None)
        draft = dict(getattr(auto, "draft", None) or {})
        plan, provider = draft.get("plan"), draft.get("provider")
        self._after_edit = (plan, list(chosen), trace)
        why_not = review_loop.review_wanted(provider, trace) if plan is not None else "there is no plan"
        if why_not:
            self._reviewed(trace, {"rounds": [], "outcome": f"not reviewed: {why_not}", "final_problems": []})
            return
        try:
            validate, apply_fixes = self._review_tools(auto, plan, provider, draft.get("placeholders") or {})
        except (OSError, ValueError, KeyError) as error:
            self._reviewed(trace, {"rounds": [], "outcome": f"not reviewed: {error}", "final_problems": []})
            return
        from project import clone_data
        self._review_journal = self._journal_of(auto, trace)
        self.review = review_loop.Review(self)
        self.review.progress.connect(self.chat_watch.progress)
        self.review.finished.connect(lambda result: self._reviewed(trace, result))
        self.review.start(provider, words=review_loop.words_of(trace, getattr(self.chat, "context", "")),
                          did=[plan.summary, *plan.notes], project_now=lambda: clone_data(self.window.editor.project),
                          apply_fixes=apply_fixes, validate=validate, kind=str(trace.used.get("kind", "")),
                          pictures=int(trace.used.get("pictures") or 0) > 0,
                          save=lambda rounds: self._review_journal({"rounds": list(rounds), "outcome": "running"}))

    @staticmethod
    def _journal_of(auto, trace):
        """save(review) writing the review - every answer of Claude's, what was applied and refused - beside the
        edit's plan in its Complete Edit journal folder (review_loop.REVIEW_FILE; the owner's proof, 20 Nov 2026:
        nobody could see why the review removed the animations). An edit outside Complete Edit keeps it in its
        trace only. A write that fails is quiet: the trace still has it."""
        import review_loop
        journal, job = getattr(auto, "journal", None), getattr(auto, "_complete_job", None)
        job_id, trace_id = str(getattr(job, "id", "") or ""), str(getattr(trace, "id", "") or "")

        def save(review: dict) -> None:
            if journal is None or not job_id:
                return
            try:
                journal.save_text(job_id, review_loop.REVIEW_FILE, review_loop.journal_text(review,
                                                                                            trace_id=trace_id))
            except (OSError, ValueError):
                pass
        return save

    def _review_tools(self, auto, plan, provider, placeholders: dict):
        """(validate(project, steps): the fixes checked on a copy against the owner's rules, apply_fixes(steps,
        number) -> bool: applied by Auto Edit as one undo step after a recovery checkpoint)."""
        import dataclasses
        import agent_runtime
        from auto_plan import DERIVED_GOALS, Plan
        goal = "polish" if plan.goal in DERIVED_GOALS else plan.goal  # A Short's fixes: in its own sequence.
        ctx = self.context(goal, placeholders, None, project=self.window.editor.project, provider=provider)
        light = dataclasses.replace(ctx, vision_store=None)

        def validate(project, steps) -> None:
            agent_runtime._real_clip_ids(steps, project)
            agent_runtime.validate_steps(project, steps, light, agent_runtime._check_context(project, light, goal))

        def apply_fixes(steps, number: int) -> bool:
            fix = Plan(goal, f"{AGENT_NAME}'s review, round {number}: Claude's fixes after watching the edit",
                       list(steps), getattr(provider, "id", ""), getattr(provider, "model", ""))
            return bool(auto is not None and auto.apply_now(fix, provider, placeholders))
        return validate, apply_fixes

    def _reviewed(self, trace, result: dict) -> None:
        """The review ended: its rounds and requests into the trace, then "What Vidu used" once the edit is done."""
        import review_loop
        self.review = None
        result = dict(result or {})
        usage = result.pop("usage", [])
        save, self._review_journal = getattr(self, "_review_journal", None), None
        if callable(save):
            save({**result, "usage": list(usage)})
        trace.review = list(getattr(trace, "review", None) or []) + [result]
        trace.usage = list(getattr(trace, "usage", None) or []) + list(usage)
        lines = review_loop.round_lines(result)
        if lines:
            trace.note = " ".join(part for part in (trace.note, *lines) if part)
        try:
            self.traces.update(trace)
        except OSError:
            pass
        self._say_used()

    def _say_used(self) -> None:
        """After the edit's job ended: the chat's "Done" first, then "What Vidu used"."""
        auto = getattr(self.window, "auto_edit", None)
        if auto is not None and (auto.job is not None or auto._complete_job is not None):
            QTimer.singleShot(200, self._say_used)
            return
        if self._after_edit is None:
            return
        plan, chosen, trace = self._after_edit
        self._after_edit = None
        if self.chat_watch is not None:
            self.chat_watch.check()
        import review_loop
        try:
            self.last_used = review_loop.used_lines(plan, chosen, trace, self.window.editor.project,
                                                    data_dir=self.window.data_dir)
        except Exception as error:  # noqa: BLE001 - the edit is done; only the list is missing
            self.last_used = [f"What Vidu used could not be listed ({error})."]
        if self.chat is not None:
            self.chat.add("vidu", "\n".join(self.last_used))

    def after_review(self) -> None:
        """New suggestions are announced once, after a review (never during editing)."""
        try:
            fresh = self.data.suggestions.announce()
        except OSError:
            return
        if fresh:
            self.window.statusBar().showMessage(text("notice_after_review", count=len(fresh)), 12000)
        self.refresh()

    # ----------------------------------------------------------------------------- the project
    def project_changed(self) -> None:
        self.traces.project_path = getattr(self.window, "project_path", None)
        self._card_previews.clear()
        self.refresh()

    def project_saved(self) -> None:
        path = getattr(self.window, "project_path", None)
        if path is not None:
            try:
                self.traces.attach(path)
            except OSError:
                pass

    def playback(self, playing: bool) -> None:
        """Runs pause while the timeline plays."""
        if playing:
            self.resume_event.clear()
        else:
            self.resume_event.set()

    # ----------------------------------------------------------------------------- remembered spellings
    def spell_cues(self, cues) -> tuple[list, str]:
        """Caption cues with the remembered spellings (auto captions, captions from a transcript); a note for the
        status bar when one was used."""
        project = self.window.editor.project
        try:
            cues, used = self.data.memory.spell_cues(cues, project_id=project.id)
            if used:
                self.data.memory.record_use(used)
        except OSError:
            return list(cues), ""
        return cues, (f" {AGENT_NAME} spelled the names as you taught it." if used else "")

    def spell_transcript(self, cues, words) -> tuple[list, list | None, str]:
        """Transcript cues [start, end, text] and the per-word timings [start, end, word] (or None) with the
        remembered spellings applied (transcripts made offline, sidecar files, auto captions); a note for the status
        bar when one was used. Word timings stay aligned: a corrected name's words share its time span."""
        project = self.window.editor.project
        try:
            memories = self.data.memory.spellings(project.id)
        except OSError:
            memories = []
        if not memories:
            return list(cues), words, ""
        from vidu_memory import spell_words
        spelled, used = self.data.memory.spell_cues(cues, project_id=project.id)
        if words:
            words, used_words = spell_words(words, memories)
            used += [ident for ident in used_words if ident not in used]
        if used:
            try:
                self.data.memory.record_use(used)
            except OSError:
                pass
        return spelled, words, (f" {AGENT_NAME} spelled the names as you taught it." if used else "")

    def spell_values(self, values: dict, keys) -> tuple[dict, str]:
        """Template text fields (lower thirds, titles) with the remembered spellings; only the fields in ``keys``
        (text), never colours, logos or durations."""
        project = self.window.editor.project
        memories = self.data.memory.spellings(project.id)
        if not memories:
            return values, ""
        result, changed, used = {}, [], set()
        for key, value in values.items():
            if key in keys and isinstance(value, str):
                new, ids = self.data.memory.spell(value, memories=memories)
                if ids:
                    changed.append(new)
                    used.update(ids)
                value = new
            result[key] = value
        if used:
            try:
                self.data.memory.record_use(used)
            except OSError:
                pass
        return result, (f"{AGENT_NAME} wrote {', '.join(repr(item[:40]) for item in changed[:2])} with the spelling "
                        "you taught it." if changed else "")

    # ----------------------------------------------------------------------------- corrections
    def thumbnail(self, name: str) -> str:
        """The picture in the monitor now, small, as evidence (empty when there is none)."""
        path = self.evidence / f"{time.strftime('%Y%m%d-%H%M%S')}-{name}.jpg"
        return str(path) if self.thumbnail_to(path) else ""

    def thumbnail_to(self, path) -> bool:
        try:
            image = self.window.preview.canvas.image
        except (AttributeError, RuntimeError):
            return False
        if image is None or image.isNull():
            return False
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        small = image.scaled(192, 108, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        return bool(small.save(str(path), "JPG", 80))

    def _command_done(self, record, before, after) -> None:
        """A caption or title edit of the owner's that corrects a spelling: a "Remember?" card (no pop-up)."""
        if record.source != "ui" or record.error or not record.changed or record.id != "graphic.update":
            return
        try:
            clip_id = record.args.get("clip_id")
            old_clip, new_clip = before.clip(clip_id), after.clip(clip_id)
            old = before.source(old_clip.source_id).graphic
            new = after.source(new_clip.source_id).graphic
            if old is None or new is None or old.kind != "text" or old.text == new.text:
                return
            from vidu_memory import find_spelling_correction
            found = find_spelling_correction(old.text, new.text)
            if found is None:
                return
            picture = self.thumbnail("spelling")
            card = self.data.suggestions.note_spelling(found[0], found[1], project=after.name, at_ms=new_clip.start_ms,
                                                       before=old.text, after=new.text,
                                                       pictures=[picture] if picture else [])
            if card is not None:
                QTimer.singleShot(0, self.refresh)  # The Inbox count changes; nothing pops up.
        except (ValueError, AttributeError, OSError):
            return


MIX_CACHE_SIZE = 16  # Measured mixes kept (a run measures one or two; the Undo of a run brings an old one back).
_MIX_CACHE: dict[str, tuple[float, float]] = {}  # Mix digest -> (LUFS, dBTP), the oldest first.
_MIX_LOCK = threading.Lock()


def measure_mix(project):
    """(integrated loudness LUFS, true peak dBTP) of the sequence's mix, rendered to a temporary WAV (EBU R128);
    None when it has no sound or cannot be rendered. A mix measured before (the same mix_digest) is not rendered
    again: one Polish run checked the same mix up to 5 times (audit item 9)."""
    if not any(source.has_audio for source in project.sources) or not project.clips:
        return None
    digest = mix_digest(project)
    if digest is not None:
        with _MIX_LOCK:
            if digest in _MIX_CACHE:
                _MIX_CACHE[digest] = _MIX_CACHE.pop(digest)  # Used now: it goes to the end (the newest).
                return _MIX_CACHE[digest]
    measured = _render_and_measure(project)
    if measured is not None and digest is not None:
        with _MIX_LOCK:
            _MIX_CACHE.pop(digest, None)
            _MIX_CACHE[digest] = measured
            while len(_MIX_CACHE) > MIX_CACHE_SIZE:
                _MIX_CACHE.pop(next(iter(_MIX_CACHE)))
    return measured


def mix_digest(project) -> str | None:
    """A digest of everything that makes the mix measure_mix renders: the sound-only FFmpeg graph and inputs that
    media_engine builds for the render (so every clip, range, gain, volume key, fade, sound effect, clean-up, track
    mute / level / ducking / bus and switched-off clip is in it), the length, and each media file's path, size and
    modification time. Pictures, titles and markers are not in it. None when the graph cannot be built (then the mix
    is rendered and not remembered)."""
    import media_engine
    from composition_data import iter_sources
    from edit_journal import hash_of, media_hash
    try:
        width, height = media_engine._dimensions(project, None)
        with media_engine.fast_effects():  # As render_project(fast=True) builds it.
            inputs, graph = media_engine._build_graph(project, width, height, source_paths={}, include_video=False,
                                                      include_audio=True, early_selection=False,
                                                      clip_seeks={}, clip_offsets={})
        files = {inputs[index + 1] for index, item in enumerate(inputs[:-1]) if item == "-i"}
        files |= {source.path for source in iter_sources(project) if source.media_type != "Graphic"}
    except Exception:  # noqa: BLE001 - a graph that cannot be built is rendered (and fails) as before
        return None
    return hash_of("mix", 1, inputs, graph, project.duration_ms, media_hash(files))


def clear_mix_cache() -> None:
    """Forget every measured mix (tests)."""
    with _MIX_LOCK:
        _MIX_CACHE.clear()


def _render_and_measure(project):
    """The measurement itself, never remembered: a render of the mix to a temporary WAV, then EBU R128."""
    import shutil
    import tempfile
    import media_engine
    folder = Path(tempfile.mkdtemp(prefix="cutroom-vidu-mix-"))
    try:
        target = folder / "mix.wav"
        media_engine.render_project(project, target, overwrite=True, fast=True, picture=False, audio_codec="wav",
                                    video_codec="h264")
        report = media_engine.analyze_loudness(target)
        return float(report["integrated_lufs"]), float(report["peak_dbfs"])
    except (media_engine.MediaError, OSError, KeyError, ValueError):
        return None
    finally:
        shutil.rmtree(folder, ignore_errors=True)


__all__ = ["MIX_CACHE_SIZE", "ViduController", "clear_mix_cache", "measure_mix", "mix_digest"]
