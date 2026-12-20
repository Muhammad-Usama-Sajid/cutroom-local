"""Templates, Recipes, Skills and Memory panels (owner's order of work, step 6: "Docking: Templates, Recipes, Skills and
Memory panels"; docking itself is workspaces.py). Each is a dockable panel the workspaces place; the window does the
work through the same commands as its menus (signals carry the request):

  Templates  saved motion titles, titles, transitions, effect presets and caption styles, plus the starter titles,
             as a grid of thumbnails (or a list) with search and categories, and one button that uses the selected
             one (insert at the playhead / apply to the selected clip); double-click uses it too
  Recipes    saved command chains (recipes.py): save the latest changes as a recipe, preview, run as one undo step,
             import / export / delete
  Skills     Vidu's skills (Phase C, plan step 15, docs/PHASE_C_SKILLS.md section 5): each with its name, description,
             goals and languages, Cutroom's own marked as such, an on / off switch; Install... (a folder or a .zip),
             Export..., Remove and Open SKILL.md
  Memory     where Vidu's memory of your style will be listed (Phase A, plan step 10); shows what is coming
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QHBoxLayout, QLineEdit, QListView, QListWidget,
                               QListWidgetItem, QMenu, QPushButton, QStackedWidget, QTreeWidget, QTreeWidgetItem,
                               QVBoxLayout, QWidget)

from flow_layout import FlowLayout
from ui_kit import Chip, EmptyState, IconButton, caption
from ui_theme import color as theme_color

TEMPLATE_GROUPS = (("motion_title", "Motion titles", "Insert at Playhead"), ("title", "Titles", "Insert at Playhead"),
                   ("transition", "Transitions", "Apply to Selected Clip"),
                   ("effect", "Effect presets", "Apply to Selected Clip"),
                   ("caption", "Caption styles", ""))
STARTERS = ("Lower Third", "Quote Card", "Vertical Caption")
# The grid's categories: (chip label, the kinds it shows). "" shows everything.
CATEGORIES = (("All", ""), ("Starters", "starter"), ("My templates", "template"), ("Motion titles", "motion_title"),
              ("Titles", "title"), ("Transitions", "transition"), ("Effects", "effect"), ("Caption styles", "caption"))
TILE = QSize(144, 81)          # A tile's picture: 16:9.
KIND_WORDS = {"starter": "Starter title", "template": "Library template", "motion_title": "Motion title",
              "title": "Title", "transition": "Transition", "effect": "Effect preset", "caption": "Caption style"}


def placeholder(name: str, kind: str) -> QPixmap:
    """The tile of an item without a preview picture: a card in the theme's colours with its kind and name, so the
    grid never shows an empty square."""
    picture = QPixmap(TILE)
    picture.fill(theme_color("surface.raised"))
    painter = QPainter(picture)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.fillRect(QRectF(0, TILE.height() - 4, TILE.width(), 4), theme_color("accent"))
    font = painter.font()
    font.setPointSizeF(max(6.5, font.pointSizeF() - 1.5))
    painter.setFont(font)
    painter.setPen(theme_color("text.muted"))
    painter.drawText(QRectF(8, 6, TILE.width() - 16, 16), Qt.AlignmentFlag.AlignLeft, KIND_WORDS.get(kind, kind))
    font.setBold(True)
    font.setPointSizeF(font.pointSizeF() + 2)
    painter.setFont(font)
    painter.setPen(theme_color("text.primary"))
    painter.drawText(QRectF(8, 24, TILE.width() - 16, TILE.height() - 34),
                     Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap, name)
    painter.end()
    return picture


class TemplatesPanel(QWidget):
    """The template library in a panel. useRequested(kind, preset id) - kind "starter" uses the starter's name, kind
    "template" a library template's id (template_format, version 2: inserted at the playhead). A library template
    can also be exported (exportTemplateRequested(id)) and deleted (deleteTemplateRequested(id)); Import... asks
    the window for a .zip (importTemplateRequested)."""
    useRequested = Signal(str, str)
    exportTemplateRequested = Signal(str)
    importTemplateRequested = Signal()
    deleteTemplateRequested = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._current = None          # (kind, id, action) of the selected item, from the grid or the list
        self._syncing = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.addWidget(caption("Your saved templates and the starter titles. Select one and use it; save new ones from "
                               "the Picture and Motion > Presets menu, Template Studio or Save Selection as Template; "
                               "library templates travel as .zip files (Export / Import)."))
        top = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search templates")
        self.search.setClearButtonEnabled(True)
        self.search.setAccessibleName("Search templates")
        self.search.textChanged.connect(lambda _text: self._filter())
        top.addWidget(self.search, 1)
        self.grid_button = IconButton("layout-grid", "Show the templates as pictures.", checkable=True)
        self.list_button = IconButton("list", "Show the templates as a list.", checkable=True)
        views = QButtonGroup(self)
        views.setExclusive(True)
        for button in (self.grid_button, self.list_button):
            views.addButton(button)
            top.addWidget(button)
        self.grid_button.setChecked(True)
        self.grid_button.toggled.connect(lambda on: self.views.setCurrentIndex(0 if on else 1))
        layout.addLayout(top)
        chips = FlowLayout(spacing=4, line_spacing=4)
        self.chips = {}
        chip_group = QButtonGroup(self)
        chip_group.setExclusive(True)
        for label, kind in CATEGORIES:
            chip = Chip(label, checked=not kind, tip=f"Show {label.lower()}." if kind else "Show every template.")
            chip.toggled.connect(lambda on: self._filter() if on else None)
            chip_group.addButton(chip)
            chips.addWidget(chip)
            self.chips[kind] = chip
        layout.addLayout(chips)
        self.grid = QListWidget()
        self.grid.setViewMode(QListView.ViewMode.IconMode)
        self.grid.setIconSize(TILE)
        self.grid.setGridSize(QSize(TILE.width() + 12, TILE.height() + 34))
        self.grid.setResizeMode(QListView.ResizeMode.Adjust)
        self.grid.setMovement(QListView.Movement.Static)
        self.grid.setWordWrap(True)
        self.grid.setUniformItemSizes(True)
        self.grid.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.grid.setAccessibleName("Templates as pictures")
        self.grid.itemSelectionChanged.connect(self._grid_selection_changed)
        self.grid.itemDoubleClicked.connect(self._use_item)
        self.empty = EmptyState("No template matches. Clear the search or choose All.")
        self.empty.setVisible(False)
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setAccessibleName("Templates")
        self.tree.setIconSize(QSize(96, 54))
        self.tree.itemSelectionChanged.connect(self._tree_selection_changed)
        self.tree.itemDoubleClicked.connect(lambda item, _column: self._use_item(item))
        self.views = QStackedWidget()
        self.views.addWidget(self.grid)
        self.views.addWidget(self.tree)
        layout.addWidget(self.views, 1)
        layout.addWidget(self.empty)
        self.use_button = QPushButton("Use")
        self.use_button.setEnabled(False)
        self.use_button.clicked.connect(self._use)
        row = FlowLayout()
        row.addWidget(self.use_button)
        self.buttons = {}
        for key, text, signal in (("export", "Export...", self.exportTemplateRequested),
                                  ("import", "Import...", self.importTemplateRequested),
                                  ("delete", "Delete", self.deleteTemplateRequested)):
            button = QPushButton(text)
            button.setAccessibleName(f"{text.rstrip('.')} template")
            if key == "import":
                button.clicked.connect(signal.emit)
            else:
                button.clicked.connect(lambda _checked=False, s=signal: self._emit_for_template(s))
                button.setEnabled(False)
            row.addWidget(button)
            self.buttons[key] = button
        layout.addLayout(row)

    def set_presets(self, presets, templates=()) -> None:
        """presets: Preset records (kind, id, name) from the PresetStore; templates: the library's summaries
        (TemplateStore.list(): id, name, use_when, preview) shown as the "Library templates" group."""
        self.tree.clear()
        starters = QTreeWidgetItem(["Starter titles"])
        for name in STARTERS:
            item = QTreeWidgetItem([name])
            item.setData(0, Qt.ItemDataRole.UserRole, ("starter", name, "Insert at Playhead"))
            starters.addChild(item)
        self.tree.addTopLevelItem(starters)
        library = QTreeWidgetItem(["Library templates"])
        for template in templates:
            item = QTreeWidgetItem([str(template.get("name", ""))])
            item.setData(0, Qt.ItemDataRole.UserRole, ("template", template["id"], "Insert at Playhead"))
            if template.get("use_when"):
                item.setToolTip(0, str(template["use_when"]))
            preview = str(template.get("preview") or "")
            if preview and Path(preview).is_file():
                pixmap = QPixmap(preview)
                if not pixmap.isNull():
                    item.setIcon(0, QIcon(pixmap))
            library.addChild(item)
        if library.childCount():
            self.tree.addTopLevelItem(library)
        for kind, title, action in TEMPLATE_GROUPS:
            group = QTreeWidgetItem([title])
            for preset in (p for p in presets if p.kind == kind):
                item = QTreeWidgetItem([preset.name])
                item.setData(0, Qt.ItemDataRole.UserRole, (kind, preset.id, action))
                if not action:
                    item.setToolTip(0, "Caption styles are offered when you create captions (Auto Captions, "
                                       "Transcribe, Captions from Transcript).")
                group.addChild(item)
            if group.childCount():
                self.tree.addTopLevelItem(group)
        self.tree.expandAll()
        self._fill_grid()
        self._filter()

    def _items(self):
        """Every usable item of the list (not the group rows), in order."""
        for top in range(self.tree.topLevelItemCount()):
            group = self.tree.topLevelItem(top)
            for index in range(group.childCount()):
                yield group.child(index)

    def _fill_grid(self) -> None:
        """One tile per item of the list: its preview picture, or a card with its kind and name."""
        self.grid.clear()
        for source in self._items():
            data = source.data(0, Qt.ItemDataRole.UserRole)
            tile = QListWidgetItem(source.text(0))
            tile.setData(Qt.ItemDataRole.UserRole, data)
            tile.setToolTip(source.toolTip(0) or f"{KIND_WORDS.get(data[0], data[0])}: {source.text(0)}")
            icon = source.icon(0)
            tile.setIcon(icon if not icon.isNull() else QIcon(placeholder(source.text(0), data[0])))
            tile.setSizeHint(self.grid.gridSize())
            self.grid.addItem(tile)

    def visible_names(self) -> list[str]:
        """The names the grid shows now (after the search and the category)."""
        return [self.grid.item(i).text() for i in range(self.grid.count()) if not self.grid.item(i).isHidden()]

    def _filter(self) -> None:
        """Hide what the search words and the category leave out, in the grid and in the list alike."""
        words = self.search.text().casefold().split()
        kind = next((key for key, chip in self.chips.items() if chip.isChecked()), "")

        def shown(name: str, data, tip: str) -> bool:
            text = f"{name} {tip} {KIND_WORDS.get(data[0], '')}".casefold()
            return (not kind or data[0] == kind) and all(word in text for word in words)
        for index in range(self.grid.count()):
            tile = self.grid.item(index)
            tile.setHidden(not shown(tile.text(), tile.data(Qt.ItemDataRole.UserRole), tile.toolTip()))
        for top in range(self.tree.topLevelItemCount()):
            group = self.tree.topLevelItem(top)
            visible = 0
            for index in range(group.childCount()):
                child = group.child(index)
                hide = not shown(child.text(0), child.data(0, Qt.ItemDataRole.UserRole), child.toolTip(0))
                child.setHidden(hide)
                visible += not hide
            group.setHidden(visible == 0)
        nothing = self.grid.count() > 0 and not self.visible_names()
        self.empty.setVisible(nothing)

    def _selected(self):
        return self._current

    def _tree_selection_changed(self) -> None:
        if self._syncing:
            return
        items = self.tree.selectedItems()
        self._current = items[0].data(0, Qt.ItemDataRole.UserRole) if items else None
        self._mirror(self.grid, lambda item: item.data(Qt.ItemDataRole.UserRole))
        self._selection_changed()

    def _grid_selection_changed(self) -> None:
        if self._syncing:
            return
        items = self.grid.selectedItems()
        self._current = items[0].data(Qt.ItemDataRole.UserRole) if items else None
        self._syncing = True
        try:
            self.tree.clearSelection()
            for item in self._items():
                if self._current is not None and item.data(0, Qt.ItemDataRole.UserRole) == self._current:
                    item.setSelected(True)
                    break
        finally:
            self._syncing = False
        self._selection_changed()

    def _mirror(self, view, data_of) -> None:
        """Select the same item in the other view, without answering its own signal."""
        self._syncing = True
        try:
            view.clearSelection()
            for index in range(view.count()):
                if self._current is not None and data_of(view.item(index)) == self._current:
                    view.item(index).setSelected(True)
                    break
        finally:
            self._syncing = False

    def _selection_changed(self) -> None:
        data = self._selected()
        self.use_button.setEnabled(bool(data and data[2]))
        self.use_button.setText(data[2] if data and data[2] else "Use")
        library = bool(data and data[0] == "template")
        self.buttons["export"].setEnabled(library)
        self.buttons["delete"].setEnabled(library)

    def _use_item(self, item) -> None:
        """Double-click: the item double-clicked is selected and used (a group row in the list is not)."""
        if not item.isSelected():
            item.setSelected(True)
        self._use()

    def _use(self) -> None:
        data = self._selected()
        if data and data[2]:
            self.useRequested.emit(data[0], data[1])

    def _emit_for_template(self, signal) -> None:
        data = self._selected()
        if data and data[0] == "template":
            signal.emit(data[1])


class RecipesPanel(QWidget):
    """Saved command chains. Each request is a signal; the window runs it through the command layer."""
    saveRequested = Signal()
    runRequested = Signal(str)
    previewRequested = Signal(str)
    importRequested = Signal()
    exportRequested = Signal(str)
    deleteRequested = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.addWidget(caption("A recipe replays a chain of changes as one undo step. Save your latest changes as a "
                               "recipe, preview what it would change, then run it. Steps that name a clip work in the "
                               "project they came from; choosing the clip at run time comes with Auto Edit."))
        self.list = QListWidget()
        self.list.setAccessibleName("Recipes")
        self.list.itemSelectionChanged.connect(self._selection_changed)
        layout.addWidget(self.list, 1)
        rows = FlowLayout()
        self.buttons = {}
        for key, text, signal in (("save", "Save Latest Changes...", self.saveRequested),
                                  ("preview", "Preview", self.previewRequested), ("run", "Run", self.runRequested),
                                  ("import", "Import...", self.importRequested),
                                  ("export", "Export...", self.exportRequested), ("delete", "Delete", self.deleteRequested)):
            button = QPushButton(text)
            if key in ("save", "import"):
                button.clicked.connect(signal.emit)
            else:
                button.clicked.connect(lambda _checked=False, s=signal: self._emit_for_selected(s))
                button.setEnabled(False)
            rows.addWidget(button)
            self.buttons[key] = button
        layout.addLayout(rows)

    def set_recipes(self, names, descriptions=None) -> None:
        current = self.selected()
        self.list.clear()
        for name in names:
            item = QListWidgetItem(name)
            if descriptions and descriptions.get(name):
                item.setToolTip(descriptions[name])
            self.list.addItem(item)
            if name == current:
                item.setSelected(True)
        self._selection_changed()

    def selected(self) -> str:
        items = self.list.selectedItems()
        return items[0].text() if items else ""

    def _selection_changed(self) -> None:
        for key in ("preview", "run", "export", "delete"):
            self.buttons[key].setEnabled(bool(self.selected()))

    def _emit_for_selected(self, signal) -> None:
        if self.selected():
            signal.emit(self.selected())


def _words(values) -> str:
    """A list of goals or languages as one short line ("documentary, polish"); "any" when the list is empty."""
    return ", ".join(str(value) for value in values or ()) or "any"


class SkillsPanel(QWidget):
    """The installed skills (skills.SkillStore): each row is the skill's name with an on / off box, Cutroom's own
    marked "(Cutroom)"; the selected skill's description, goals, languages and version show below the list. Each
    request is a signal the window carries out on the store: enabledChanged(id, on), installRequested("folder" or
    "zip"), exportRequested(id), removeRequested(id), openRequested(id) (Open SKILL.md)."""
    enabledChanged = Signal(str, bool)
    installRequested = Signal(str)
    exportRequested = Signal(str)
    removeRequested = Signal(str)
    openRequested = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.addWidget(caption("Skills teach Vidu a kind of video: Bayan etiquette, Urdu captions, Shorts hooks, "
                               "documentary structure, podcasts. Auto Edit's planner reads the skills that are on and "
                               "fit the goal; switch one off and the planner no longer sees it. A skill holds text, "
                               "example plans and preferences, never code."))
        self.list = QListWidget()
        self.list.setAccessibleName("Skills")
        self.list.itemSelectionChanged.connect(self._selection_changed)
        self.list.itemChanged.connect(self._item_changed)
        layout.addWidget(self.list, 1)
        self.details = caption("Select a skill to see what it teaches.")
        self.details.setAccessibleName("Skill details")
        self.details.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.details)
        row = FlowLayout()
        self.buttons = {}
        install = QPushButton("Install...")
        install.setAccessibleName("Install skill")
        menu = QMenu(install)
        self.install_actions = {"folder": menu.addAction("From a Folder..."),
                                "zip": menu.addAction("From a .zip File...")}
        for kind, action in self.install_actions.items():
            action.triggered.connect(lambda _checked=False, k=kind: self.installRequested.emit(k))
        install.setMenu(menu)
        row.addWidget(install)
        self.buttons["install"] = install
        for key, text, name, signal in (("export", "Export...", "Export skill", self.exportRequested),
                                        ("remove", "Remove", "Remove skill", self.removeRequested),
                                        ("open", "Open SKILL.md", "Open the skill's SKILL.md", self.openRequested)):
            button = QPushButton(text)
            button.setAccessibleName(name)
            button.setEnabled(False)
            button.clicked.connect(lambda _checked=False, s=signal: self._emit_for_selected(s))
            row.addWidget(button)
            self.buttons[key] = button
        layout.addLayout(row)
        self._skills: dict[str, dict] = {}
        self._selection_changed()

    def set_skills(self, skills) -> None:
        """skills: one dict per installed skill - id, name, description, goals, languages, version, enabled and
        first_party (true for the skills Cutroom ships) - in the order to show; the selection is kept by id."""
        current = self.selected()
        self.list.blockSignals(True)
        self.list.clear()
        self._skills = {}
        for skill in skills:
            ident = str(skill.get("id", ""))
            if not ident:
                continue
            self._skills[ident] = dict(skill)
            name = str(skill.get("name") or ident)
            item = QListWidgetItem(f"{name}  (Cutroom)" if skill.get("first_party") else name)
            item.setData(Qt.ItemDataRole.UserRole, ident)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if skill.get("enabled", True) else Qt.CheckState.Unchecked)
            item.setToolTip(str(skill.get("description") or ""))
            self.list.addItem(item)
            if ident == current:
                item.setSelected(True)
        self.list.blockSignals(False)
        self._selection_changed()

    def selected(self) -> str:
        items = self.list.selectedItems()
        return str(items[0].data(Qt.ItemDataRole.UserRole)) if items else ""

    def select(self, skill_id: str) -> None:
        """Select the skill's row (nothing when the panel does not list it)."""
        for row in range(self.list.count()):
            item = self.list.item(row)
            item.setSelected(item.data(Qt.ItemDataRole.UserRole) == skill_id)

    def is_enabled(self, skill_id: str) -> bool:
        """Whether the skill's box is ticked (False for an id the panel does not list)."""
        for row in range(self.list.count()):
            item = self.list.item(row)
            if item.data(Qt.ItemDataRole.UserRole) == skill_id:
                return item.checkState() == Qt.CheckState.Checked
        return False

    @staticmethod
    def describe(skill: dict) -> str:
        """The details of one skill: what it teaches, its goals and languages, who made it, its version, on or off."""
        origin = "Shipped with Cutroom" if skill.get("first_party") else "Installed by you"
        if skill.get("author") and not skill.get("first_party"):
            origin += f" (made by {skill['author']})"
        return "\n".join((str(skill.get("description") or "No description."),
                          f"Goals: {_words(skill.get('goals'))}. Languages: {_words(skill.get('languages'))}.",
                          f"{origin}; version {skill.get('version') or '-'}; "
                          f"{'on' if skill.get('enabled', True) else 'off'}."))

    def _selection_changed(self) -> None:
        skill = self._skills.get(self.selected())
        self.details.setText(self.describe(skill) if skill else
                             "Select a skill to see what it teaches." if self._skills else
                             "No skill is installed. Install... adds one from a folder or a .zip.")
        for key in ("export", "remove", "open"):
            self.buttons[key].setEnabled(skill is not None)

    def _item_changed(self, item) -> None:
        ident = str(item.data(Qt.ItemDataRole.UserRole) or "")
        if ident not in self._skills:
            return
        on = item.checkState() == Qt.CheckState.Checked
        if bool(self._skills[ident].get("enabled", True)) == on:
            return
        self._skills[ident]["enabled"] = on
        if ident == self.selected():
            self.details.setText(self.describe(self._skills[ident]))
        self.enabledChanged.emit(ident, on)

    def _emit_for_selected(self, signal) -> None:
        if self.selected():
            signal.emit(self.selected())


# (The Memory placeholder of step 6 became the Memory tab of the Vidu panel in step 10: vidu_panel.py.)

__all__ = ["RecipesPanel", "SkillsPanel", "TemplatesPanel"]
