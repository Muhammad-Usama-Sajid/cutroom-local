"""Asset Hub: the entry of the extension (Cutroom Local Extension API v2, with the v2.1 rows of docs/ASSET_HUB.md).

``activate(api)`` registers the command fixture ``asset-hub`` and the five ``asset.*`` commands on the command
layer, saves the three finishing templates into the core template library, adds the docked "Asset Hub" panel and
two Extensions menu commands: "Asset Hub..." (show the panel) and "Import From Browser Download..." (a file the
browser saved, with its source, author and licence). ``self_check(api)`` is the install check the Self-Test runs.

The package's other files (hub.py: the logic; sources.py: the online sources; panel.py: the PySide6 panel) are
loaded by path with a package-specific module name, so the extension works wherever Cutroom installed it and never
shadows a module of the app. A missing panel module is reported in the log and the status line, never fatal.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
PACKAGE = "cutroom_extension_asset_hub"


def load_module(name: str, *, fresh: bool = False):
    """Load a sibling file of this package as ``cutroom_extension_asset_hub.<name>``."""
    full = f"{PACKAGE}.{name}"
    module = sys.modules.get(full)
    path = HERE / f"{name}.py"
    if module is not None and not fresh and getattr(module, "__file__", "") == str(path):
        return module
    spec = importlib.util.spec_from_file_location(full, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"{path} is missing from the Asset Hub package.")
    module = importlib.util.module_from_spec(spec)
    sys.modules[full] = module
    spec.loader.exec_module(module)
    return module


def _import_from_browser(api, hub, hub_module) -> None:
    """Import From Browser Download... from the Extensions menu: the file dialog and the fields, then the hub's
    browser import on a job. Without a window (headless) it refuses with a sentence."""
    from PySide6.QtWidgets import QApplication, QDialog, QFileDialog
    if QApplication.instance() is None:
        raise hub_module.HubError("Import From Browser Download needs the Cutroom window; in a script call "
                                  "hub.browser_import(path, source=..., author=..., licence=..., url=...).")
    path, _filter = QFileDialog.getOpenFileName(None, "Import a browser download", "",
                                                "Pictures, video and sound (*.png *.jpg *.jpeg *.webp *.gif *.svg "
                                                "*.mp4 *.mov *.webm *.mkv *.mp3 *.wav *.ogg *.flac *.m4a);;"
                                                "All files (*)")
    if not path:
        return
    try:
        panel_module = load_module("panel")
        dialog = panel_module.ImportDialog(path)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        fields = dialog.values()
    except (ImportError, AttributeError):
        from PySide6.QtWidgets import QInputDialog
        fields = {}
        for name, question in (("source", "Source (for example Flaticon):"), ("author", "Author:"),
                               ("licence", "Licence (for example CC BY, CC0, Flaticon Free License):"),
                               ("url", "Page URL:")):
            value, accepted = QInputDialog.getText(None, "Import a browser download", question)
            if not accepted:
                return
            fields[name] = value
    fields = {name: str(fields.get(name, "") or "").strip() for name in ("source", "author", "licence", "url")}

    def work(cancel, progress):
        progress("Checking and importing the file...")
        return hub.browser_import(path, source=fields["source"], author=fields["author"],
                                  licence=fields["licence"], url=fields["url"])

    def done(record):
        record = record or {}
        credit = str(record.get("credit", "") or "")
        api.show_status(f"Imported '{record.get('name', Path(path).name)}' into the asset library"
                        + (f" with the credit \"{credit}\"." if credit else "."))

    api.run_job(work, done, failed=lambda message: api.show_status(message), label="Importing the download")


def activate(api) -> None:
    """Called by Cutroom when the extension starts."""
    hub_module = load_module("hub", fresh=True)
    hub = hub_module.Hub(api)
    if hasattr(api, "register_command") and hasattr(api, "register_fixture"):
        hub.register()
    else:
        api.log.warning("This Cutroom has no api.register_command: the asset.* commands are not available; the "
                        "Asset Hub needs Extension API v2.1.")
    try:
        hub.ensure_templates()
    except ValueError as error:  # The finishing templates are needed for animations only; the rest works.
        api.log.warning("The finishing templates could not be saved: %s", error)

    def make_panel():
        panel_module = load_module("panel")
        return panel_module.AssetHubPanel(api, hub)

    try:
        api.add_panel("hub", "Asset Hub", make_panel)
    except (ImportError, ValueError) as error:
        api.log.warning("The Asset Hub panel could not be added: %s", error)
        api.show_status(f"The Asset Hub panel could not be added: {error}")

    def show_hub():
        api.show_panel("hub")

    def import_download():
        _import_from_browser(api, hub, hub_module)

    api.add_command("Asset Hub...", show_hub)
    api.add_command("Import From Browser Download...", import_download)
    api.log.info("Asset Hub %s ready", hub_module.VERSION)


def self_check(api) -> dict:
    """The Self-Test's install check: {"ok": bool, "detail": text}."""
    return load_module("hub", fresh=True).run_self_check(api)
