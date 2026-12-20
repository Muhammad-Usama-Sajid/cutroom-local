"""The window side of the Brand Kit (owner's addendum r3 section 6): the Brand Kit panel's requests carried out with
the window's services, and the kit's place in new projects, captions, titles, exports and opened projects.

  - A file added to a kit is probed and content-checked first, on a worker thread while the window stays
    responsive: a blocked file is refused, a held one is used only after the owner confirms it (logged).
  - Project changes run through the brand.* commands (Editor.apply_brand_kit, ...), one undo each.
  - A project records the kit version it used. When the kit has a newer version (on open, or after a save), the
    project is OFFERED the update, never changed silently; "No" keeps the recorded version for this session, and
    new captions, titles and the export watermark keep following the recorded version.
  - Kit fonts are registered with Qt at start and after each change, so the preview and exports draw them.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from pathlib import Path

from PySide6.QtCore import QEventLoop, QObject, Qt, QTimer
from PySide6.QtWidgets import QApplication, QFileDialog, QInputDialog, QMessageBox

import brand_kit
from brand_kit import BrandKitError, BrandKitStore, HeldMedia

DIALOG_OPTIONS = QFileDialog.Option.DontUseNativeDialog
PICTURES = "Pictures (*.png *.jpg *.jpeg *.webp *.bmp *.tif *.tiff)"
VIDEOS = "Videos and pictures (*.mp4 *.mov *.mkv *.webm *.avi *.m4v *.ogv *.png *.jpg *.jpeg *.webp)"


class BrandKitController(QObject):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.store = BrandKitStore(Path(window.data_dir) / "brand_kits")
        self.panel = None
        self._declined: set[tuple] = set()  # (project, kit id, version) the owner said No to this session.
        self.register_fonts()

    # ----------------------------------------------------------------------------- kits and fonts
    def register_fonts(self, kit_id: str = "") -> None:
        """Kit font files become usable by the preview and exports (each file once)."""
        try:
            kits = [self.store.get(kit_id)] if kit_id else self.store.kits()
            paths = [path for kit in kits for path in brand_kit.font_files(kit, self.store.kit_folder(kit["id"]))]
            brand_kit.register_fonts(paths)
        except (BrandKitError, OSError):
            pass

    def resolved(self, kit_id: str, version: int | None = None) -> dict:
        kit = self.store.resolved(kit_id, version)
        brand_kit.register_fonts(brand_kit.font_files(kit, self.store.kit_folder(kit_id)))
        return kit

    def project_kit(self, project=None) -> dict | None:
        """The kit version the project recorded (Project.brand_kit), resolved; None without one on this PC."""
        project = project or self.window.editor.project
        record = getattr(project, "brand_kit", None) or {}
        if not record:
            return None
        try:
            return self.resolved(record["id"], record["version"])
        except (BrandKitError, OSError):
            return None

    def connect(self, panel) -> None:
        self.panel = panel
        panel.applyRequested.connect(self.apply)
        panel.introRequested.connect(lambda kit_id: self._command(kit_id, "insert_brand_intro", "Inserted the intro"))
        panel.outroRequested.connect(lambda kit_id: self._command(kit_id, "insert_brand_outro", "Inserted the outro"))
        panel.watermarkRequested.connect(
            lambda kit_id: self._command(kit_id, "add_brand_watermark", "Added the watermark"))
        panel.mediaRequested.connect(self.add_media)
        panel.fontRequested.connect(self.add_font)
        panel.importRequested.connect(self.import_kit)
        panel.saved.connect(self.kit_saved)
        panel.statusMessage.connect(self.window.statusBar().showMessage)

    # ----------------------------------------------------------------------------- using a kit on the project
    def apply(self, kit_id: str) -> bool:
        try:
            kit = self.resolved(kit_id)
        except BrandKitError as error:
            self.window._error("Apply Brand Kit", str(error))
            return False
        counted = []
        if not self.window._edit(lambda: counted.append(self.window.editor.apply_brand_kit(kit))):
            return False
        self.window.statusBar().showMessage(f"Applied the Brand Kit '{kit['name']}' (version {kit['version']}): "
                                            f"{counted[0]} captions, lower thirds and titles follow it. Undo reverts.")
        return True

    def _command(self, kit_id: str, method: str, done: str) -> bool:
        try:
            kit = self.resolved(kit_id)
        except BrandKitError as error:
            self.window._error("Brand Kit", str(error))
            return False
        if not self.window._edit(lambda: getattr(self.window.editor, method)(kit)):
            return False
        self.window.statusBar().showMessage(f"{done} of the Brand Kit '{kit['name']}'. Undo reverts it.")
        return True

    # ----------------------------------------------------------------------------- versions
    def kit_saved(self, kit_id: str) -> None:
        self.register_fonts(kit_id)
        self.offer_update()

    def offer_update(self) -> bool:
        """A newer version of the project's kit is offered, never applied silently. True when it was applied."""
        window = self.window
        record = getattr(window.editor.project, "brand_kit", None) or {}
        if not record:
            return False
        try:
            kit = self.resolved(record["id"])
        except (BrandKitError, OSError):
            return False
        if kit["version"] <= record["version"]:
            return False
        key = (str(getattr(window, "project_path", "") or id(window.editor.project)), kit["id"], kit["version"])
        if key in self._declined:
            return False
        answer = QMessageBox.question(
            window, "Brand Kit Updated",
            f"The Brand Kit '{kit['name']}' has a newer version ({kit['version']}); this project uses version "
            f"{record['version']}. Update this project's captions, lower thirds and titles to it? (One undo step. "
            "Intro, outro and watermark clips already placed stay as they are.)",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes:
            self._declined.add(key)
            window.statusBar().showMessage(f"This project keeps version {record['version']} of the Brand Kit "
                                           f"'{kit['name']}'.")
            return False
        return self.apply(kit["id"])

    # ----------------------------------------------------------------------------- new projects, captions, titles
    def new_project(self) -> bool:
        """File > New Project with Brand Kit: a new project that records the kit, so its captions, titles and the
        export watermark follow it from the start."""
        window = self.window
        kits = self.store.kits()
        if not kits:
            window.statusBar().showMessage("Make a Brand Kit first: Window > Brand Kit > New...")
            window.workspaces.dock("brand_kit").show()
            return False
        names = [kit["name"] for kit in kits]
        name, accepted = QInputDialog.getItem(window, "New Project with Brand Kit", "Brand Kit:", names, 0, False)
        if not accepted or window.job or not window._confirm_unsaved():
            return False
        from project import Editor, Project
        kit = self.resolved(kits[names.index(name)]["id"])
        scratch = Editor(Project.new())
        scratch._command_depth = 1  # Part of making the project, not an edit in its history.
        scratch.apply_brand_kit(kit)
        window.project_path = None
        window._replace_project(scratch.project, saved=True)
        window.last_save_label.setText("Not saved")
        window.statusBar().showMessage(f"New project with the Brand Kit '{kit['name']}': captions and titles follow "
                                       "it; Brand Kit panel > Insert Intro / Outro / Add Watermark when the edit is "
                                       "done (Export can add the watermark too).")
        return True

    def caption_payload(self, payload: dict) -> dict:
        """The default caption style in the project's kit (a caption preset the owner chose is used as it is)."""
        kit = self.project_kit()
        if kit is None:
            return payload
        from effects import graphic_from_dict
        payload = dict(payload)
        graphic = graphic_from_dict(dict(payload["graphic"]))
        brand_kit.style_graphic(kit, graphic, "caption")
        payload["graphic"] = asdict(graphic)
        return payload

    def title_payload(self, payload: dict, style: str) -> dict:
        """A starter title in the project's kit: lower thirds take the lower-third style, captions the caption
        style, other titles the title style."""
        kit = self.project_kit()
        if kit is None or "project" not in payload:
            return payload
        role = {"Lower Third": "lower_third", "Vertical Caption": "caption"}.get(style, "title")
        return {**payload, "project": brand_kit.style_composition(kit, payload["project"], role)}

    # ----------------------------------------------------------------------------- export
    def export_kit_name(self, project=None) -> str:
        """The kit name for Export's "Add the Brand Kit watermark" box ("" when the project has none here)."""
        kit = self.project_kit(project)
        if kit is None or not (kit["logos"].get(kit["watermark"]["logo"]) or kit["logos"].get("primary")):
            return ""
        return kit["name"]

    def watermarked(self, snapshot):
        """The export snapshot with the kit's watermark added (unless one of the kit's logos is already on it)."""
        kit = self.project_kit(snapshot)
        if kit is None:
            raise ValueError("This project's Brand Kit is not on this PC, so its watermark cannot be added.")
        from project import Editor, normalized_path
        logos = {normalized_path(record["file"]) for record in kit["logos"].values() if record}
        for source in snapshot.sources:
            graphic = source.graphic
            if graphic is not None and graphic.kind == "image" and normalized_path(graphic.text) in logos:
                return snapshot  # The watermark was placed by hand already.
        scratch = Editor(snapshot)
        scratch._command_depth = 1  # Only the export copy changes; the project and its history do not.
        try:
            scratch.add_brand_watermark(kit)
        except BrandKitError as error:  # Turned off for vertical sequences: the export goes on without it.
            self.window.statusBar().showMessage(str(error))
            return snapshot
        return scratch.project

    # ----------------------------------------------------------------------------- adding files
    def _run(self, message: str, function):
        """Run ``function`` on a worker thread while the window stays responsive; returns its result or raises."""
        window = self.window
        executor = ThreadPoolExecutor(1, thread_name_prefix="cutroom-brand-kit")
        future = executor.submit(function)
        loop = QEventLoop()
        timer = QTimer()
        timer.setInterval(30)
        timer.timeout.connect(lambda: loop.quit() if future.done() else None)
        if self.panel is not None:
            self.panel.setEnabled(False)
        window.statusBar().showMessage(message)
        QApplication.setOverrideCursor(Qt.CursorShape.BusyCursor)
        try:
            timer.start()
            if not future.done():
                loop.exec()
        finally:
            timer.stop()
            QApplication.restoreOverrideCursor()
            executor.shutdown(wait=False)
            try:
                if self.panel is not None:
                    self.panel.setEnabled(True)
            except RuntimeError:  # The window closed meanwhile.
                pass
        return future.result()

    def _alive(self) -> bool:
        """False once the window or the panel was deleted while _run spun the event loop (the owner closed
        Cutroom during a file check): the steps after the check have nothing left to show the result in."""
        import shiboken6
        return shiboken6.isValid(self.window) and (self.panel is None or shiboken6.isValid(self.panel))

    def _check(self, path, media_type, duration_ms):
        return self.window.content_policy.check_file(path, media_type=media_type, duration_ms=duration_ms)

    def add_media(self, group: str, key: str) -> bool:
        """Choose a picture or video for a kit slot; it is probed, copied into the kit and content-checked."""
        panel, window = self.panel, self.window
        if panel is None or panel.working is None:
            return False
        title = "Choose Logo" if group == "logos" else f"Choose {group.capitalize()} ({key})"
        path, _filter = QFileDialog.getOpenFileName(window, title, "", PICTURES if group == "logos" else VIDEOS,
                                                    options=DIALOG_OPTIONS)
        if not path:
            return False
        from copy import deepcopy
        from media_engine import MediaError, probe_media
        working = deepcopy(panel.working)
        try:
            record = self._run(f"Checking {Path(path).name}...", lambda: self.store.add_media(
                working, group, key, path, probe=probe_media, check=self._check))
        except HeldMedia as held:
            if not self._alive():
                return False
            answer = QMessageBox.question(
                window, "Brand Kit", f"{held} Use it in the kit only if it has no nudity or sexual content. Use it?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
            if answer != QMessageBox.StandardButton.Yes:
                return False
            window.content_policy.confirm(held.path)
            record = held.record
        except (BrandKitError, MediaError, OSError) as error:
            if self._alive():
                window._error("Brand Kit", str(error))
            return False
        if not self._alive():
            return False  # The window closed during the check: nothing is left to add the file to.
        panel.media_added(group, key, record)
        window.statusBar().showMessage(f"Added {Path(path).name} to the kit. Save Kit keeps it.")
        return True

    def add_font(self, role: str) -> bool:
        panel, window = self.panel, self.window
        if panel is None or panel.working is None:
            return False
        path, _filter = QFileDialog.getOpenFileName(window, "Add Font File", "", "Fonts (*.ttf *.otf *.ttc)",
                                                    options=DIALOG_OPTIONS)
        if not path:
            return False
        licence, accepted = QInputDialog.getText(window, "Font Licence", "The font's licence (noted when the kit is "
                                                 "exported), for example SIL Open Font License:")
        if not accepted:
            return False
        try:
            font = self.store.add_font(panel.working, role, path, licence)
        except (BrandKitError, OSError) as error:
            window._error("Brand Kit", str(error))
            return False
        panel.font_added(role)
        window.statusBar().showMessage(f"The {role} font is now {font['family']} (kept in the kit). Save Kit keeps "
                                       "it.")
        return True

    def import_kit(self) -> bool:
        """Import a kit .zip; its pictures and videos are content-checked before the kit can be used."""
        window = self.window
        path, _filter = QFileDialog.getOpenFileName(window, "Import Brand Kit", "", "Brand Kit (*.zip)",
                                                    options=DIALOG_OPTIONS)
        if not path:
            return False
        try:
            kit = self.store.import_zip(path)
        except (BrandKitError, OSError) as error:
            window._error("Import Brand Kit", str(error))
            return False
        folder = self.store.kit_folder(kit["id"])
        records = [record for group in ("logos", "intro", "outro") for record in kit[group].values() if record]

        def check_all():
            return [(record, self._check(folder / record["file"], record["media_type"], record["duration_ms"]))
                    for record in records]
        try:
            results = self._run(f"Checking the files of '{kit['name']}'...", check_all)
        except Exception as error:  # noqa: BLE001 - an unreadable file means the kit is not used
            self.store.delete(kit["id"])
            if self._alive():
                window._error("Import Brand Kit", f"The kit's files could not be checked ({error}).")
            return False
        if not self._alive():  # The window closed during the check: a kit that needs the owner's word is not kept.
            if any(not verdict.usable for _record, verdict in results):
                self.store.delete(kit["id"])
            return False
        blocked = [record["name"] for record, verdict in results if verdict.status == "blocked"]
        held = [(record, verdict) for record, verdict in results if not verdict.usable and verdict.status != "blocked"]
        if blocked:
            self.store.delete(kit["id"])
            window._error("Import Brand Kit", f"{', '.join(blocked)} cannot be used: Cutroom does not edit nude or "
                                              "sexually explicit content (content policy). The kit was not imported.")
            return False
        if held:
            names = ", ".join(record["name"] for record, _verdict in held)
            answer = QMessageBox.question(
                window, "Import Brand Kit", f"The content check is unsure about {names}. Import the kit only if they "
                "have no nudity or sexual content. Import it?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
            if answer != QMessageBox.StandardButton.Yes:
                self.store.delete(kit["id"])
                return False
            for record, _verdict in held:
                window.content_policy.confirm(folder / record["file"])
        self.register_fonts(kit["id"])
        if self.panel is not None:
            self.panel.refresh(kit["id"])
        window.statusBar().showMessage(f"Imported the Brand Kit '{kit['name']}'.")
        return True


__all__ = ["BrandKitController"]
