"""AI Template Studio: the entry of the extension (Cutroom Local Extension API v2).

``activate(api)`` adds the docked "Template Studio" panel and two commands to the Extensions menu: "Open Template
Studio" and "Save Selection as Template...". ``self_check(api)`` is the install check the Self-Test runs: it
generates one template (from the built-in example when no local model is configured), saves it into the library,
reads it back and deletes it.

The package's other files (studio.py: the logic; panel.py: the PySide6 panel) are loaded by path with a package-
specific module name, so the extension works wherever Cutroom installed it and never shadows a module of the app.
Only the ``api`` object, the standard library and PySide6 are used: no editor internals.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
PACKAGE = "cutroom_extension_template_studio"


def load_module(name: str, *, fresh: bool = False):
    """Load a sibling file of this package as ``cutroom_extension_template_studio.<name>``."""
    full = f"{PACKAGE}.{name}"
    module = sys.modules.get(full)
    path = HERE / f"{name}.py"
    if module is not None and not fresh and getattr(module, "__file__", "") == str(path):
        return module
    spec = importlib.util.spec_from_file_location(full, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"{path} is missing from the Template Studio package.")
    module = importlib.util.module_from_spec(spec)
    sys.modules[full] = module
    spec.loader.exec_module(module)
    return module


def activate(api) -> None:
    """Called by Cutroom when the extension starts."""
    studio_module = load_module("studio", fresh=True)
    studio = studio_module.Studio(api)
    holder = {}

    def make_panel():
        panel_module = load_module("panel")
        widget = panel_module.TemplateStudioPanel(api, studio)
        holder["widget"] = widget
        return widget

    def open_studio():
        api.show_panel("studio")

    def save_selection():
        api.show_panel("studio")
        widget = holder.get("widget")
        if widget is None:
            api.show_status("Open the Template Studio panel, then use Save Selection as Template.")
            return
        widget.save_selection()

    api.add_panel("studio", "Template Studio", make_panel)
    api.add_command("Open Template Studio", open_studio)
    api.add_command("Save Selection as Template...", save_selection)
    api.log.info("AI Template Studio %s ready", studio_module.VERSION)


def self_check(api) -> dict:
    """The Self-Test's install check: {"ok": bool, "detail": text}."""
    return load_module("studio", fresh=True).run_self_check(api)
