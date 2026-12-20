"""Example Cutroom Local extension, API version 2 (docs/EXTENSION_API_V2.md).

Install it with Extensions > Manage Extensions > Install from Folder and pick
this folder (or zip it first). It shows the v2 additions a small extension
uses: a docked panel (Window > Panel Demo; in the Graphics workspace by
default), a command run through the command layer (one undo step, logged as
extension:panel-demo), a background job whose result arrives on the UI thread,
the extension's own settings, a ``self_check`` the Self-Test runs, and (API
v2.1, step 12) a command of its own in the command layer, ``panel_demo.chapter``,
that Auto Edit can plan with and the Self-Test checks through its example.
"""

PANEL = "demo"


def add_chapter(editor, position_ms, name="Chapter"):
    """The handler of panel_demo.chapter: handler(editor, **args). It runs as an Editor method, so the core
    commands it calls are part of its one undo step and its run is in the history and the execution log."""
    return editor.add_marker(position_ms, name)


def activate(api):
    from PySide6.QtWidgets import QLabel, QPushButton, QVBoxLayout, QWidget

    # The extension's own command: "<prefix>.<verb>", the prefix being the id with non-letters as "_" (the
    # manifest may name another with "command_prefix"). Registered like a core command, gone with the extension.
    api.register_command({
        "id": "panel_demo.chapter", "title": "Add a chapter marker",
        "description": "Adds a chapter marker at a position (a demo of an extension's own command).",
        "use_when": "A chapter should be marked for the viewer.",
        "params": [{"name": "position_ms", "type": "int", "required": True, "minimum": 0,
                    "description": "Where the chapter starts, in milliseconds."},
                   {"name": "name", "type": "str", "default": "Chapter", "description": "The chapter's name."}],
        "result": "the marker id", "goals": ["structure"], "handler": add_chapter,
        "example": {"fixture": "basic", "args": {"position_ms": 2000, "name": "Demo chapter"}, "expect": "change"}})

    def add_marker():
        try:
            # One registered command: validated, logged with the source extension:panel-demo, one undo step.
            marker_id = api.run_command("marker.add", {"position_ms": 0, "name": "Panel demo"})
        except ValueError as error:  # An ExtensionError says why in words safe to show.
            api.show_status(str(error))
            return
        api.show_status(f"Added marker {marker_id} (Edit > Undo takes it back).")

    def count_in_background():
        project = api.project_snapshot()  # A private copy: safe to read on the worker.

        def work(cancel_event, progress):
            total = 0
            for index, clip in enumerate(project.clips):
                if cancel_event.is_set():
                    return None
                total += clip.duration_ms
                progress(round((index + 1) * 100 / len(project.clips)))
            return total

        def done(total):  # On the UI thread.
            api.settings.set("last_total_ms", total)
            api.show_status(f"The clips add up to {(total or 0) / 1000:.1f} s.")

        api.run_job(work, done, failed=lambda message: api.show_status(f"Counting failed: {message}"),
                    label="Panel Demo counts the clips")

    def build():
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.addWidget(QLabel(f"Panel Demo (extension API {api.api_version}, Cutroom {api.app_version})"))
        add = QPushButton("Add a Marker at 0")
        add.setToolTip("Runs marker.add through the command layer: one undo step.")
        add.clicked.connect(add_marker)
        count = QPushButton("Count Clip Time in the Background")
        count.clicked.connect(count_in_background)
        layout.addWidget(add)
        layout.addWidget(count)
        layout.addStretch()
        return widget

    api.add_panel(PANEL, "Panel Demo", build)
    api.add_command("Show Panel Demo", lambda: api.show_panel(PANEL))


def self_check(api):
    """The Self-Test's extensions part runs this: the API answers, a dry run works, the settings persist."""
    problems = []
    if not api.app_version:
        problems.append("no app version")
    report = api.dry_run("marker.add", {"position_ms": 0, "name": "check"})
    if not report.get("ok"):
        problems.append(f"dry run: {report.get('error')}")
    api.settings.set("self_check", api.app_version)
    if api.settings.get("self_check") != api.app_version:
        problems.append("settings did not persist")
    if problems:
        return {"ok": False, "error": "; ".join(problems)}
    return {"ok": True, "detail": f"dry run of marker.add fine; settings kept in {api.data_dir}"}
