"""Visual layer grouping and explicit local/static-world parenting choices."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFormLayout,
    QLabel, QLineEdit, QListWidget, QListWidgetItem, QVBoxLayout)


class GroupDialog(QDialog):
    def __init__(self, project, selected="", parent=None, *, include_audio=False):
        super().__init__(parent)
        self.setWindowTitle("Create Visual Layer Group")
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Group visual layers while keeping their local animation. Child audio uses its existing tracks."))
        self.name = QLineEdit("Layer Group")
        self.name.setMaxLength(128)
        layout.addWidget(self.name)
        self.layers = QListWidget()
        for clip in project.clips:
            if project.track(clip.track_id).kind != "Video" and not include_audio:
                continue
            item = QListWidgetItem(("[Group] " if clip.is_group else "") + project.source(clip.source_id).name)
            item.setData(Qt.ItemDataRole.UserRole, clip.id)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if clip.id == selected else Qt.CheckState.Unchecked)
            self.layers.addItem(item)
        layout.addWidget(self.layers)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def clip_ids(self):
        return [self.layers.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.layers.count())
                if self.layers.item(i).checkState() == Qt.CheckState.Checked]


class ParentDialog(QDialog):
    def __init__(self, project, clip, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Visual Layer Parent")
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Parents control visual transforms. Group transforms are edited and animated in Picture and Motion."))
        form = QFormLayout()
        self.parent_combo = QComboBox()
        self.parent_combo.addItem("None (sequence)", "")
        from layer_groups import descendants
        excluded = {clip.id, *(c.id for c in descendants(project, clip.id))} if clip.is_group else {clip.id}
        for group in project.clips:
            if group.is_group and group.id not in excluded:
                self.parent_combo.addItem(project.source(group.source_id).name, group.id)
        self.parent_combo.setCurrentIndex(max(0, self.parent_combo.findData(clip.parent_id)))
        form.addRow("Parent", self.parent_combo)
        self.mode = QComboBox()
        self.mode.addItem("Keep local animation", False)
        self.mode.addItem("Keep world pose (static transforms)", True)
        form.addRow("Reparenting", self.mode)
        layout.addLayout(form)
        layout.addWidget(QLabel("World-pose mode adjusts static position, scale, rotation and opacity. Animated/effect-heavy layers use local mode."))
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
