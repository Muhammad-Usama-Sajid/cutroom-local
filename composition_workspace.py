"""A normal editor workspace for a child project; applying is one parent edit."""
from copy import deepcopy

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox, QToolBar

from composition_data import checked_project, update_composition
from main_window import MainWindow
from project import Editor


class CompositionWorkspace(MainWindow):
    def __init__(self, owner, source_id):
        self.owner, self.source_id = owner, source_id
        super().__init__(data_dir=owner.data_dir, offer_recovery=False)
        self.setParent(owner, Qt.WindowType.Window)
        self.setWindowModality(Qt.WindowModality.ApplicationModal)
        self.editor = Editor(checked_project(owner.editor.project.source(source_id).graphic.composition))
        toolbar = QToolBar("Composition", self)
        toolbar.addAction("Apply and Return", self.apply_and_return)
        toolbar.addAction("Discard Unapplied Changes", self.discard_and_return)
        self.addToolBar(toolbar)
        self._refresh()

    def apply(self):
        if self.job:
            self.statusBar().showMessage("Finish or cancel the media job before applying the composition.")
            return False
        if self.owner._edit(lambda: self.owner.editor.update_composition(self.source_id, self.editor.project)):
            self.editor.mark_saved()
            return True
        return False

    def apply_and_return(self):
        if self.apply():
            self.close()

    def discard_and_return(self):
        self.editor.mark_saved()
        self.close()

    def save(self, *, save_as=False):
        if not self.apply():
            return False
        return self.owner.save(save_as=save_as)

    def autosave(self, *, checkpoint=False):
        child = getattr(self, "_composition_workspace", None)
        if child:
            return child.autosave(checkpoint=checkpoint)
        snapshot = deepcopy(self.editor.project)
        workspace = self
        try:
            while isinstance(workspace, CompositionWorkspace):
                parent = deepcopy(workspace.owner.editor.project)
                update_composition(parent, workspace.source_id, snapshot)
                snapshot, workspace = parent, workspace.owner
            snapshot.validate()
            workspace.recovery.snapshot(snapshot, str(workspace.project_path) if workspace.project_path else None)
        except (OSError, ValueError) as error:
            self.statusBar().showMessage(f"Composition recovery failed: {error}")

    def _confirm_unsaved(self):
        if not self.editor.dirty:
            return True
        answer = QMessageBox.question(self, "Unapplied Composition", "Apply these changes to the parent sequence?",
            QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel)
        return self.apply() if answer == QMessageBox.StandardButton.Save else answer == QMessageBox.StandardButton.Discard

    def closeEvent(self, event):
        super().closeEvent(event)
        if event.isAccepted():
            self.owner._composition_workspace = None
            self.owner._refresh()
