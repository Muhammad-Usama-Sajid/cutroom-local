"""Brand Kit panel (owner's addendum r3 section 6: "Brand Kit panel in the docking system to create, edit, duplicate
and delete kits. Several kits are allowed, one per channel or series").

The panel edits a working copy of the chosen kit; Save writes it to the BrandKitStore and its version goes up (the
open project is then offered the new version, never changed silently). The panel itself does what touches only the
kit store (new, duplicate, delete, save, export). What needs the window is a request (a signal): adding a file (it is
probed and content-checked first), importing a kit (its files are checked), and using the kit on the project (the
brand.* commands, one undo each).
"""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QCheckBox, QColorDialog, QComboBox, QDoubleSpinBox, QFileDialog, QFontComboBox,
                               QFormLayout, QFrame, QGridLayout, QGroupBox, QHBoxLayout, QInputDialog, QLabel,
                               QLineEdit, QMessageBox, QPushButton, QScrollArea, QVBoxLayout, QWidget)

import brand_kit
from brand_kit import ASPECTS, COLOR_ROLES, CORNERS, FONT_ROLES, LOGO_ROLES, STYLE_ROLES, BrandKitError
from flow_layout import FlowLayout
from ui_kit import caption

TITLES = {"primary": "Primary", "accent": "Accent", "background": "Background", "text": "Text",
          "caption_highlight": "Caption highlight", "heading": "Heading", "body": "Body", "caption": "Caption",
          "light": "Light", "dark": "Dark", "icon": "Icon (small sizes)", "lower_third": "Lower third",
          "title": "Title", "thumbnail": "Thumbnail", "top_left": "Top left", "top_right": "Top right",
          "bottom_left": "Bottom left", "bottom_right": "Bottom right", "intro": "Intro", "outro": "Outro"}
DIALOG = QFileDialog.Option.DontUseNativeDialog


class BrandKitPanel(QWidget):
    """Create, edit, duplicate, delete, import and export Brand Kits, and use one on the project."""
    applyRequested = Signal(str)       # kit id: brand.apply on the project
    introRequested = Signal(str)       # brand.insert_intro
    outroRequested = Signal(str)       # brand.insert_outro
    watermarkRequested = Signal(str)   # brand.watermark
    mediaRequested = Signal(str, str)  # group ("logos" / "intro" / "outro"), key: the window adds a checked file
    fontRequested = Signal(str)        # font role: the window adds a font file (with its licence)
    importRequested = Signal()         # the window imports a .zip and checks its files
    saved = Signal(str)                # kit id, after Save (the window offers the new version to the project)
    statusMessage = Signal(str)

    def __init__(self, store, parent=None):
        super().__init__(parent)
        self.store = store
        self.working: dict | None = None  # The chosen kit as edited (Save writes it).
        self.dirty = False
        self._loading = False
        outer = QVBoxLayout(self)
        outer.setContentsMargins(6, 6, 6, 6)
        outer.addWidget(caption("A Brand Kit keeps a channel's logos, colours, fonts, intro, outro and watermark. "
                              "Edit a kit and Save; projects that used an older version are asked before they "
                              "change."))
        row = QHBoxLayout()
        self.kit_combo = QComboBox()
        self.kit_combo.setAccessibleName("Brand Kit")
        self.kit_combo.currentIndexChanged.connect(self._kit_chosen)
        row.addWidget(self.kit_combo, 1)
        outer.addLayout(row)
        manage = FlowLayout()
        self.buttons: dict[str, QPushButton] = {}
        for key, text, slot in (("new", "New...", self.new_kit), ("duplicate", "Duplicate...", self.duplicate_kit),
                                ("delete", "Delete", self.delete_kit), ("import", "Import...", self.importRequested.emit),
                                ("export", "Export...", self.export_kit)):
            button = QPushButton(text)
            button.clicked.connect(lambda _checked=False, s=slot: s())
            manage.addWidget(button)
            self.buttons[key] = button
        outer.addLayout(manage)
        self.version_label = caption("")
        outer.addWidget(self.version_label)

        body = QWidget()
        self.body_layout = QVBoxLayout(body)
        self.body_layout.setContentsMargins(0, 0, 0, 0)
        self._build_identity()
        self._build_media()
        self._build_watermark()
        self._build_styles()
        self.body_layout.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidget(body)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        outer.addWidget(scroll, 1)
        self.editor_widgets = [body]

        use = FlowLayout()
        for key, text, signal in (("save", "Save Kit", None), ("apply", "Apply to Project", self.applyRequested),
                                  ("intro", "Insert Intro", self.introRequested),
                                  ("outro", "Insert Outro", self.outroRequested),
                                  ("watermark", "Add Watermark", self.watermarkRequested)):
            button = QPushButton(text)
            if signal is None:
                button.clicked.connect(self.save_kit)
            else:
                button.clicked.connect(lambda _checked=False, s=signal: self._request(s))
            use.addWidget(button)
            self.buttons[key] = button
        outer.addLayout(use)
        self.refresh()

    # ----------------------------------------------------------------------------- building the editor
    def _group(self, title: str) -> QGridLayout:
        box = QGroupBox(title)
        grid = QGridLayout(box)
        grid.setContentsMargins(6, 6, 6, 6)
        grid.setColumnStretch(1, 1)
        self.body_layout.addWidget(box)
        return grid

    def _build_identity(self) -> None:
        grid = self._group("Name and colours")
        self.name_edit = QLineEdit()
        self.name_edit.setMaxLength(80)
        self.name_edit.setAccessibleName("Kit name")
        self.name_edit.textEdited.connect(self._name_edited)
        grid.addWidget(QLabel("Name"), 0, 0)
        grid.addWidget(self.name_edit, 0, 1, 1, 2)
        self.color_buttons: dict[str, QPushButton] = {}
        for row, role in enumerate(COLOR_ROLES, start=1):
            button = QPushButton()
            button.setAccessibleName(f"{TITLES[role]} colour")
            button.clicked.connect(lambda _checked=False, r=role: self._choose_color(r))
            grid.addWidget(QLabel(TITLES[role]), row, 0)
            grid.addWidget(button, row, 1, 1, 2)
            self.color_buttons[role] = button
        grid = self._group("Fonts (files are kept in the kit, so it renders the same on any PC)")
        self.font_combos: dict[str, QFontComboBox] = {}
        self.font_licences: dict[str, QLineEdit] = {}
        self.font_files: dict[str, QLabel] = {}
        for index, role in enumerate(FONT_ROLES):
            row = index * 3
            combo = QFontComboBox()
            combo.setAccessibleName(f"{TITLES[role]} font")
            combo.currentFontChanged.connect(lambda font, r=role: self._family_chosen(r, font.family()))
            add = QPushButton("Font File...")
            add.setToolTip("Add a .ttf / .otf file (Urdu and Arabic fonts too); the kit keeps a copy.")
            add.clicked.connect(lambda _checked=False, r=role: self.fontRequested.emit(r))
            grid.addWidget(QLabel(TITLES[role]), row, 0)
            grid.addWidget(combo, row, 1)
            grid.addWidget(add, row, 2)
            file_label = caption("")
            grid.addWidget(file_label, row + 1, 1, 1, 2)
            licence = QLineEdit()
            licence.setPlaceholderText("Licence (for example SIL Open Font License)")
            licence.setAccessibleName(f"{TITLES[role]} font licence")
            licence.textEdited.connect(lambda text, r=role: self._licence_edited(r, text))
            grid.addWidget(licence, row + 2, 1, 1, 2)
            self.font_combos[role], self.font_files[role], self.font_licences[role] = combo, file_label, licence

    def _build_media(self) -> None:
        self.media_labels: dict[tuple[str, str], QLabel] = {}
        grid = self._group("Logos")
        slots = [("logos", role, TITLES[role]) for role in LOGO_ROLES]
        self._media_rows(grid, slots)
        grid = self._group("Intro and outro (16:9 and 9:16 versions)")
        self._media_rows(grid, [(group, aspect, f"{TITLES[group]} {aspect}") for group in ("intro", "outro")
                                for aspect in ASPECTS])

    def _media_rows(self, grid: QGridLayout, slots) -> None:
        for row, (group, key, title) in enumerate(slots):
            label = QLabel("None")
            label.setProperty("role", "caption")
            choose = QPushButton("Choose...")
            choose.setAccessibleName(f"Choose {title}")
            choose.clicked.connect(lambda _checked=False, g=group, k=key: self.mediaRequested.emit(g, k))
            clear = QPushButton("Clear")
            clear.setAccessibleName(f"Clear {title}")
            clear.clicked.connect(lambda _checked=False, g=group, k=key: self._clear_media(g, k))
            grid.addWidget(QLabel(title), row * 2, 0)
            grid.addWidget(choose, row * 2, 1)
            grid.addWidget(clear, row * 2, 2)
            grid.addWidget(label, row * 2 + 1, 0, 1, 3)
            self.media_labels[(group, key)] = label

    def _build_watermark(self) -> None:
        grid = self._group("Watermark")
        self.watermark_logo = QComboBox()
        for role in LOGO_ROLES:
            self.watermark_logo.addItem(TITLES[role], role)
        self.watermark_logo.setAccessibleName("Watermark logo")
        self.watermark_logo.currentIndexChanged.connect(lambda _i: self._watermark_edited())
        grid.addWidget(QLabel("Logo"), 0, 0)
        grid.addWidget(self.watermark_logo, 0, 1, 1, 2)
        self.on_shorts = QCheckBox("Show on Shorts (9:16)")
        self.on_shorts.toggled.connect(lambda _on: self._watermark_edited())
        grid.addWidget(self.on_shorts, 1, 0, 1, 3)
        self.watermark_fields: dict[str, dict] = {}
        row = 2
        for aspect in ASPECTS:
            heading = QLabel(aspect)
            heading.setStyleSheet("font-weight: 600;")
            grid.addWidget(heading, row, 0, 1, 3)
            corner = QComboBox()
            for name in CORNERS:
                corner.addItem(TITLES[name], name)
            corner.setAccessibleName(f"{aspect} watermark corner")
            corner.currentIndexChanged.connect(lambda _i: self._watermark_edited())
            fields = {"position": corner}
            grid.addWidget(QLabel("Corner"), row + 1, 0)
            grid.addWidget(corner, row + 1, 1, 1, 2)
            for offset, (key, title, low, high) in enumerate((("size", "Size (% of width)", 2, 50),
                                                              ("opacity", "Opacity (%)", 5, 100),
                                                              ("margin", "Margin (% of width)", 0, 20)), start=2):
                spin = QDoubleSpinBox()
                spin.setRange(low, high)
                spin.setDecimals(1)
                spin.setSuffix(" %")
                spin.setAccessibleName(f"{aspect} watermark {key}")
                spin.valueChanged.connect(lambda _v: self._watermark_edited())
                grid.addWidget(QLabel(title), row + offset, 0)
                grid.addWidget(spin, row + offset, 1, 1, 2)
                fields[key] = spin
            self.watermark_fields[aspect] = fields
            row += 5

    def _build_styles(self) -> None:
        grid = self._group("Default styles (applied to captions, lower thirds and titles)")
        self.style_fields: dict[str, dict] = {}
        row = 0
        for role in STYLE_ROLES:
            heading = QLabel(TITLES[role])
            heading.setStyleSheet("font-weight: 600;")
            grid.addWidget(heading, row, 0, 1, 3)
            row += 1
            fields = {}
            keys = [("font", "Font", FONT_ROLES, False), ("color", "Text colour", COLOR_ROLES, False),
                    ("background", "Box colour", COLOR_ROLES, True)]
            if role == "caption":
                keys.append(("highlight", "Word highlight", COLOR_ROLES, True))
            if role == "thumbnail":
                keys.append(("accent", "Accent", COLOR_ROLES, True))
            for key, title, choices, optional in keys:
                combo = QComboBox()
                if optional:
                    combo.addItem("Keep as it is", "")
                for choice in choices:
                    combo.addItem(TITLES[choice], choice)
                combo.setAccessibleName(f"{TITLES[role]} {title.lower()}")
                combo.currentIndexChanged.connect(lambda _i: self._styles_edited())
                grid.addWidget(QLabel(title), row, 0)
                grid.addWidget(combo, row, 1, 1, 2)
                fields[key] = combo
                row += 1
            self.style_fields[role] = fields

    # ----------------------------------------------------------------------------- showing a kit
    def refresh(self, choose: str = "") -> None:
        """Reload the kit list (keeping the chosen kit, or choosing ``choose``)."""
        current = choose or (self.working or {}).get("id", "")
        kits = self.store.kits()
        self.kit_combo.blockSignals(True)
        self.kit_combo.clear()
        for kit in kits:
            self.kit_combo.addItem(kit["name"], kit["id"])
        index = max(0, self.kit_combo.findData(current)) if kits else -1
        self.kit_combo.setCurrentIndex(index)
        self.kit_combo.blockSignals(False)
        self._load(kits[index] if kits else None)

    def kit_id(self) -> str:
        return (self.working or {}).get("id", "")

    def _kit_chosen(self, index: int) -> None:
        kit_id = self.kit_combo.itemData(index) or ""
        if kit_id == self.kit_id():
            return
        if self.dirty and not self._settle_changes():
            self.kit_combo.blockSignals(True)
            self.kit_combo.setCurrentIndex(max(0, self.kit_combo.findData(self.kit_id())))
            self.kit_combo.blockSignals(False)
            return
        try:
            self._load(self.store.get(kit_id) if kit_id else None)
        except BrandKitError as error:
            self.statusMessage.emit(str(error))

    def _settle_changes(self) -> bool:
        """Unsaved edits before switching kits: Save, Discard or stay (Cancel)."""
        answer = QMessageBox.question(self, "Brand Kit", f"Save the changes to '{self.working['name']}'?",
                                      QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard
                                      | QMessageBox.StandardButton.Cancel)
        if answer == QMessageBox.StandardButton.Save:
            return self.save_kit()
        if answer == QMessageBox.StandardButton.Discard:
            self.dirty = False
            return True
        return False

    def _load(self, kit: dict | None) -> None:
        self.working = deepcopy(kit) if kit else None
        self.dirty = False
        has = kit is not None
        for widget in self.editor_widgets:
            widget.setEnabled(has)
        for key in ("duplicate", "delete", "export", "save", "apply", "intro", "outro", "watermark"):
            self.buttons[key].setEnabled(has)
        self._loading = True
        try:
            self._show_fields()
        finally:
            self._loading = False
        self._update_state()

    def _show_fields(self) -> None:
        kit = self.working
        if kit is None:
            self.name_edit.clear()
            self.version_label.setText("No Brand Kit yet. Choose New... to make one for your channel.")
            return
        self.name_edit.setText(kit["name"])
        for role, button in self.color_buttons.items():
            self._paint_color(button, kit["colors"][role])
        for role in FONT_ROLES:
            font = kit["fonts"][role]
            self.font_combos[role].setCurrentFont(font["family"])
            if self.font_combos[role].currentFont().family() != font["family"]:
                self.font_combos[role].setEditText(font["family"])  # A kit font not installed on this PC.
            self.font_licences[role].setText(font.get("licence", ""))
            self.font_files[role].setText(f"Kit file: {Path(font['file']).name}" if font.get("file")
                                          else "Installed font (no file in the kit)")
        for (group, key), label in self.media_labels.items():
            record = kit[group].get(key)
            label.setText(self._describe(record))
        mark = kit["watermark"]
        self.watermark_logo.setCurrentIndex(max(0, self.watermark_logo.findData(mark["logo"])))
        self.on_shorts.setChecked(mark["on_shorts"])
        for aspect, fields in self.watermark_fields.items():
            place = mark[aspect]
            fields["position"].setCurrentIndex(max(0, fields["position"].findData(place["position"])))
            for key in ("size", "opacity", "margin"):
                fields[key].setValue(place[key] * 100)
        for role, fields in self.style_fields.items():
            style = kit["styles"][role]
            for key, combo in fields.items():
                combo.setCurrentIndex(max(0, combo.findData(style.get(key, ""))))

    @staticmethod
    def _describe(record) -> str:
        if not record:
            return "None"
        size = f", {record['width']}x{record['height']}" if record.get("width") else ""
        length = f", {record['duration_ms'] / 1000:g} s" if record["media_type"] == "Video" else ""
        return f"{record.get('name') or Path(record['file']).name}{size}{length}"

    @staticmethod
    def _paint_color(button: QPushButton, value: str) -> None:
        colour = QColor(value)
        brightness = 0.299 * colour.red() + 0.587 * colour.green() + 0.114 * colour.blue()  # As the eye sees it.
        text = "#000000" if brightness > 150 else "#ffffff"
        button.setText(value)
        button.setStyleSheet(f"background: {value}; color: {text};")

    def _update_state(self) -> None:
        kit = self.working
        if kit is None:
            return
        unsaved = " - unsaved changes" if self.dirty else ""
        self.version_label.setText(f"Version {kit['version']}, saved {kit.get('updated', '')}{unsaved}")
        self.buttons["save"].setEnabled(self.dirty)

    def _edited(self) -> None:
        if not self._loading and self.working is not None:
            self.dirty = True
            self._update_state()

    # ----------------------------------------------------------------------------- editing
    def _name_edited(self, text: str) -> None:
        if self.working is not None and text.strip():
            self.working["name"] = text.strip()[:80]
            self._edited()

    def _choose_color(self, role: str) -> None:
        if self.working is None:
            return
        colour = QColorDialog.getColor(QColor(self.working["colors"][role]), self, f"{TITLES[role]} colour",
                                       QColorDialog.ColorDialogOption.DontUseNativeDialog)
        if colour.isValid():
            self.working["colors"][role] = colour.name()
            self._paint_color(self.color_buttons[role], colour.name())
            self._edited()

    def _family_chosen(self, role: str, family: str) -> None:
        if self._loading or self.working is None or not family:
            return
        font = self.working["fonts"][role]
        if family != font["family"]:
            # An installed font replaces the kit's file for this role (the file stays in the kit folder).
            self.working["fonts"][role] = {"family": family, "file": "", "licence": font.get("licence", "")}
            self.font_files[role].setText("Installed font (no file in the kit)")
            self._edited()

    def _licence_edited(self, role: str, text: str) -> None:
        if self.working is not None:
            self.working["fonts"][role]["licence"] = text.strip()[:200]
            self._edited()

    def _clear_media(self, group: str, key: str) -> None:
        if self.working is not None and self.working[group].get(key) is not None:
            self.store.place(self.working, group, key, None)
            self.media_labels[(group, key)].setText("None")
            self._edited()

    def media_added(self, group: str, key: str, record: dict) -> None:
        """The window put a checked file in a slot of the working kit."""
        self.store.place(self.working, group, key, record)
        self.media_labels[(group, key)].setText(self._describe(record))
        self._edited()

    def font_added(self, role: str) -> None:
        """The window put a font file in the working kit (BrandKitStore.add_font)."""
        self._loading = True
        try:
            self._show_fields()
        finally:
            self._loading = False
        self._edited()

    def _watermark_edited(self) -> None:
        if self._loading or self.working is None:
            return
        mark = self.working["watermark"]
        mark["logo"] = self.watermark_logo.currentData()
        mark["on_shorts"] = self.on_shorts.isChecked()
        for aspect, fields in self.watermark_fields.items():
            mark[aspect] = {"position": fields["position"].currentData(),
                            **{key: round(fields[key].value() / 100, 4) for key in ("size", "opacity", "margin")}}
        self._edited()

    def _styles_edited(self) -> None:
        if self._loading or self.working is None:
            return
        for role, fields in self.style_fields.items():
            self.working["styles"][role] = {key: combo.currentData() for key, combo in fields.items()}
        self._edited()

    # ----------------------------------------------------------------------------- the kit store
    def save_kit(self) -> bool:
        if self.working is None:
            return False
        try:
            saved = self.store.save(deepcopy(self.working))
        except (BrandKitError, OSError) as error:
            QMessageBox.warning(self, "Save Brand Kit", str(error))
            return False
        self.working, self.dirty = saved, False
        self.refresh(saved["id"])
        self.statusMessage.emit(f"Saved the Brand Kit '{saved['name']}' (version {saved['version']}).")
        self.saved.emit(saved["id"])
        return True

    def new_kit(self) -> None:
        if self.dirty and not self._settle_changes():
            return
        name, accepted = QInputDialog.getText(self, "New Brand Kit", "Kit name (for example the channel's name):")
        if not accepted or not name.strip():
            return
        try:
            kit = self.store.create(name)
        except (BrandKitError, OSError) as error:
            QMessageBox.warning(self, "New Brand Kit", str(error))
            return
        self.refresh(kit["id"])
        self.statusMessage.emit(f"Made the Brand Kit '{kit['name']}'. Add its logos, colours and fonts, then Save.")

    def duplicate_kit(self) -> None:
        if self.working is None or (self.dirty and not self._settle_changes()):
            return
        name, accepted = QInputDialog.getText(self, "Duplicate Brand Kit", "Name of the copy:",
                                              text=f"{self.working['name']} copy")
        if not accepted:
            return
        try:
            kit = self.store.duplicate(self.working["id"], name)
        except (BrandKitError, OSError) as error:
            QMessageBox.warning(self, "Duplicate Brand Kit", str(error))
            return
        self.refresh(kit["id"])

    def delete_kit(self) -> None:
        if self.working is None:
            return
        answer = QMessageBox.question(self, "Delete Brand Kit",
                                      f"Remove the Brand Kit '{self.working['name']}' from the list? Its files stay "
                                      "on this PC, so projects that used its intro, outro or logo keep them.")
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            self.store.delete(self.working["id"])
        except (BrandKitError, OSError) as error:
            QMessageBox.warning(self, "Delete Brand Kit", str(error))
            return
        self.working, self.dirty = None, False
        self.refresh()

    def export_kit(self) -> None:
        if self.working is None or (self.dirty and not self._settle_changes()):
            return
        path, _filter = QFileDialog.getSaveFileName(self, "Export Brand Kit", f"{self.working['name']}.zip",
                                                    "Brand Kit (*.zip)", options=DIALOG)
        if not path:
            return
        try:
            written = self.store.export_zip(self.working["id"], path)
        except (BrandKitError, OSError) as error:
            QMessageBox.warning(self, "Export Brand Kit", str(error))
            return
        self.statusMessage.emit(f"Exported the Brand Kit to {written} (the README lists the font licences).")

    def _request(self, signal) -> None:
        """A project action uses the saved kit: unsaved edits are saved first (or the action waits)."""
        if self.working is None or (self.dirty and not self._settle_changes()):
            return
        signal.emit(self.working["id"])


__all__ = ["BrandKitPanel"]
