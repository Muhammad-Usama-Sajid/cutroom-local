"""Publish: the entry of the extension (Cutroom Local Extension API v2, with the v2.2 rows of docs/PUBLISHING.md).

``activate(api)`` registers the command fixture ``publishing`` and the four ``publish.*`` commands on the command
layer, adds the docked "Publish" panel and the Extensions menu command "Publish..." (show the panel).
``self_check(api)`` is the install check the Self-Test runs (no network, no sign-in).

The package's other files (publishing.py: the logic; platforms.py: YouTube, TikTok and the folder; checks.py: the
pre-publish checks; panel.py: the PySide6 panel) are loaded by path with a package-specific module name, so the
extension works wherever Cutroom installed it and never shadows a module of the app. A missing panel module is
reported in the log and the status line, never fatal.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
PACKAGE = "cutroom_extension_publishing"


def load_module(name: str, *, fresh: bool = False):
    """Load a sibling file of this package as ``cutroom_extension_publishing.<name>``."""
    full = f"{PACKAGE}.{name}"
    module = sys.modules.get(full)
    path = HERE / f"{name}.py"
    if module is not None and not fresh and getattr(module, "__file__", "") == str(path):
        return module
    if fresh:  # A fresh logic module loads its siblings fresh too (an update replaced the files).
        for sibling in ("platforms", "checks", "release", "linking"):
            sys.modules.pop(f"{PACKAGE}.{sibling}", None)
    spec = importlib.util.spec_from_file_location(full, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"{path} is missing from the Publishing package.")
    module = importlib.util.module_from_spec(spec)
    sys.modules[full] = module
    spec.loader.exec_module(module)
    return module


def activate(api) -> None:
    """Called by Cutroom when the extension starts."""
    publishing = load_module("publishing", fresh=True)
    pub = publishing.Publisher(api)
    if hasattr(api, "register_command") and hasattr(api, "register_fixture"):
        pub.register()
    else:
        api.log.warning("This Cutroom has no api.register_command: the publish.* commands are not available; "
                        "Publish needs Extension API v2.1.")
    if not hasattr(api, "export"):
        api.log.warning("This Cutroom has no api.export: Publish needs Extension API v2.2 to export and upload.")

    def make_panel():
        panel_module = load_module("panel")
        return panel_module.PublishPanel(api, pub)

    try:
        api.add_panel("publish", "Publish", make_panel)
    except (ImportError, ValueError) as error:
        api.log.warning("The Publish panel could not be added: %s", error)
        api.show_status(f"The Publish panel could not be added: {error}")

    def show_panel():
        api.show_panel("publish")

    api.add_command("Publish...", show_panel)
    api.log.info("Publish %s ready", publishing.VERSION)


def self_check(api) -> dict:
    """The Self-Test's install check: {"ok": bool, "detail": text}."""
    return load_module("publishing", fresh=True).run_self_check(api)
