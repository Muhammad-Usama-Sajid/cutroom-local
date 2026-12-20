"""Explicit export settings (video formats or sound only) and destination approval before rendering."""

import math
import os
from pathlib import Path
import re
import tempfile

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFileDialog, QFormLayout, QGroupBox,
    QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton, QSpinBox,
    QStyle, QVBoxLayout,
)

import export_defaults
import hardware
from media_engine import EXPORT_PRESETS, LOUDNESS_TARGETS, LOUDNESS_TRUE_PEAK_DB, SOUND_EXPORTS
import ui_kit

# Phase E wave 1 (combined report rank 20): the Upload master choices (owner question 7: 1080p is the default).
# 1440p only from footage of 1440p or more (the owner's decision 52, R18); WhatsApp groups (decision 52, R17).
UPLOAD_MASTER_CHOICES = (("Off", "off"),
                         ("YouTube upload master (1080p; 1080 x 1920 for Shorts)", "1080"),
                         ("YouTube upload master at 1440p (only for footage of 1440p or more)", "1440"),
                         ("WhatsApp group (H.264 720p, each file under 60 MB)", "whatsapp"))
UPLOAD_VALUES = ("1080", "1440", "whatsapp")
NO_1440 = ("1440p is offered only when the footage is 1440p or larger (your choice of 14 November). This footage is "
           "smaller, so it is uploaded at 1080p.")
# The Preset list's WhatsApp entry: it chooses the WhatsApp upload setting below (not a size of EXPORT_TARGETS).
WHATSAPP_PRESET = "WhatsApp group (H.264 720p, under 60 MB a file)"
_FROM_THIS_PROCESS = object()  # ExportDialog's hardware_record default: the encoder test of this session, if any.

QUICKTIME_CODECS = ("prores4444", "prores422hq")
FRACTIONAL_RATES = ("30000/1001", "24000/1001", "60000/1001", "120000/1001")  # The Frame rate list's exact rates.
# Plan v2 section 6.3 row 6: the loudness target (two loudnorm passes inside the export, media_engine).
LOUDNESS_CHOICES = (("Off (the export audit still checks -14 LUFS)", "off"),
                    ("-14 LUFS (YouTube, Shorts, web video)", -14.0),
                    ("-16 LUFS (podcasts, talks)", -16.0),
                    ("Custom", "custom"))
LOUDNESS_OFF_HINT = ("The sound is exported as mixed. The export audit still checks it against -14 LUFS and repairs "
                     "it with a gain when it is off by more than 1 LU.")
LOUDNESS_ON_HINT = ("Two passes after the render: the sound is measured, then brought to {target:g} LUFS exactly, "
                    "with peaks at most {peak:g} dBTP; the picture is untouched. The export's record and the status "
                    "line show the loudness before and after.")


def ask_existing_output(parent, target: Path, kept: Path) -> str:
    """The file ``target`` exists: "replace", "keep" (export as ``kept`` instead, decision X9) or "cancel"."""
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Icon.Question)
    box.setWindowTitle(f"Replace Existing {target.suffix[1:].upper() or 'File'}")
    box.setText(f"This file already exists:\n{target}")
    box.setInformativeText(f"Replace it, or keep both and save the new export as \"{kept.name}\"?")
    replace = box.addButton("Replace", QMessageBox.ButtonRole.DestructiveRole)
    keep = box.addButton("Keep both", QMessageBox.ButtonRole.AcceptRole)
    cancel = box.addButton(QMessageBox.StandardButton.Cancel)
    box.setDefaultButton(keep)
    box.setEscapeButton(cancel)
    box.exec()
    clicked = box.clickedButton()
    return "replace" if clicked is replace else "keep" if clicked is keep else "cancel"


def output_suffix(codec: str) -> str:
    """The file extension a format writes."""
    if codec in SOUND_EXPORTS:
        return SOUND_EXPORTS[codec]["suffix"]
    return ".mov" if codec in QUICKTIME_CODECS else ".mp4"


_KNOWN_SUFFIXES = (".mp4", ".mov", *(spec["suffix"] for spec in SOUND_EXPORTS.values()))


_INVALID_NAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED_NAMES = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}


# Named starting points; choosing one only fills the controls below (all stay editable).
# None for size = Match Sequence. Quality names come from EXPORT_PRESETS.
EXPORT_TARGETS = {
    "YouTube / web 1080p": {"size": (1920, 1080), "quality": "High", "codec": "h264"},
    "YouTube 4K": {"size": (3840, 2160), "quality": "High", "codec": "h264"},
    "Vertical 1080x1920 (Shorts / Reels / TikTok)": {"size": (1080, 1920), "quality": "High", "codec": "h264"},
    "Square 1080x1080": {"size": (1080, 1080), "quality": "High", "codec": "h264"},
    "Archive master (H.265, sequence size)": {"size": None, "quality": "High", "codec": "hevc"},
    "Small review copy 720p": {"size": (1280, 720), "quality": "Small File", "codec": "h264"},
}


class ExportDialog(QDialog):
    """The main Export command opens this dialog; only Export accepts it.

    ``settings()`` returns the currently displayed values even after Cancel,
    allowing the application to retain a failed/retried export's choices. The
    dialog's acceptance validates everything and authorizes an overwrite of the
    final suffixed path, never an unconfirmed filename chosen during Browse.
    """

    def __init__(self, project, *, initial: dict | None = None, parent=None, brand_kit_name: str = "",
                 project_path=None, today=None, hardware_record=_FROM_THIS_PROCESS):
        super().__init__(parent)
        self.project = project
        # The per-PC encoder test (hardware.probe / hardware.load_record): Fast export is offered only for an encoder
        # it confirmed. By default the test already run in this session (None before any test: software only).
        self.hardware_record = hardware.cached_probe() if hardware_record is _FROM_THIS_PROCESS else hardware_record
        # The saved project's file (None: not saved yet): the default folder, and a file no export may replace.
        self.project_path = Path(project_path) if project_path else None
        self._brand_kit_name = brand_kit_name
        self._approved_path = None
        initial = initial or {}
        self.setWindowTitle("Export Media")
        self.resize(670, 580)
        self.setMinimumWidth(560)
        layout = QVBoxLayout(self)
        title = QLabel("Export Media")
        title_font = title.font()
        title_font.setPointSize(17)
        title_font.setBold(True)
        title.setFont(title_font)
        layout.addWidget(title)
        introduction = QLabel("Choose the output file and encoding settings. Rendering starts only when you click Export. "
                              "For the sound alone (MP3, WAV, ...) choose a \"Sound only\" format.")
        introduction.setWordWrap(True)
        layout.addWidget(introduction)

        # X9: "Project Name - YYYY-MM-DD.mp4" beside the project, or in Documents\Cutroom Exports when unsaved.
        default_path = export_defaults.default_output_path(project, self.project_path, today=today)
        self._exports_folder = None if self.project_path else default_path.parent
        proposed = Path(initial.get("path") or default_path)
        file_name = initial.get("filename", proposed.name)
        folder = initial.get("folder", str(proposed.parent))

        output_group = QGroupBox("Output file")
        output_form = QFormLayout(output_group)
        self.file_name = QLineEdit(str(file_name))
        self.file_name.setAccessibleName("Output file name")
        self.folder = QLineEdit(str(folder))
        self.folder.setAccessibleName("Destination folder")
        self.browse_button = QPushButton("Browse...")
        self.browse_button.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_DirOpenIcon))
        self.browse_button.clicked.connect(self.browse)
        folder_row = QHBoxLayout()
        folder_row.addWidget(self.folder, 1)
        folder_row.addWidget(self.browse_button)
        output_form.addRow("File name", self.file_name)
        output_form.addRow("Destination folder", folder_row)
        self.output_path_label = QLabel()
        self.output_path_label.setWordWrap(True)
        self.output_path_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.output_path_label.setAccessibleName("Full output path")
        output_form.addRow("Full output path", self.output_path_label)
        layout.addWidget(output_group)

        encoding_group = QGroupBox("Encoding")
        encoding_form = QFormLayout(encoding_group)
        self.quality_combo = QComboBox()
        self.quality_combo.addItems(list(EXPORT_PRESETS))
        self.quality_combo.setCurrentText(initial.get("quality", "High"))
        self.quality_label = QLabel()
        self.quality_label.setWordWrap(True)
        self.range_combo = QComboBox()
        self.range_combo.setAccessibleName("Export range")
        self.range_combo.addItem("Whole timeline", "all")
        has_range = bool(project.timeline_in_ms) or project.timeline_out_ms is not None
        if has_range:
            end = project.timeline_out_ms if project.timeline_out_ms is not None else project.duration_ms
            self.range_combo.addItem(
                f"Timeline In to Out ({project.timeline_in_ms/1000:.2f}-{end/1000:.2f} s)", "in-out")
            if initial.get("range") == "in-out":
                self.range_combo.setCurrentIndex(1)
        self.range_combo.setToolTip("Set Timeline In / Out on the timeline toolbar to export only that part.")
        encoding_form.addRow("Range", self.range_combo)
        self.target_combo = QComboBox()
        self.target_combo.setAccessibleName("Export preset")
        self.target_combo.addItem("Custom (choose below)")
        self.target_combo.addItems(list(EXPORT_TARGETS))
        self.target_combo.addItem(WHATSAPP_PRESET)
        self.target_combo.setToolTip("Fills size, quality and codec for a destination; everything stays editable.")
        encoding_form.addRow("Preset", self.target_combo)
        self.codec_combo = QComboBox()
        self.codec_combo.setAccessibleName("Export format")
        self.codec_combo.addItem("H.264 (most compatible)", "h264")
        self.codec_combo.addItem("H.265 / HEVC (smaller files, slower export unless Fast export)", "hevc")
        self.codec_combo.addItem("ProRes 4444 with transparency (.mov, for titles/overlays)", "prores4444")
        self.codec_combo.addItem("ProRes 422 HQ intermediate (.mov, for grading / other editors)", "prores422hq")
        self.codec_combo.insertSeparator(self.codec_combo.count())
        for key, spec in SOUND_EXPORTS.items():
            self.codec_combo.addItem(f"Sound only: {spec['label']}", key)
        self.codec_combo.setToolTip("Video formats export picture and sound; \"Sound only\" formats export just the "
                                    "sequence's sound mix (volume keys, fades and audio effects included).")
        self.codec_combo.setCurrentIndex(max(0, self.codec_combo.findData(initial.get("codec", "h264"))))
        encoding_form.addRow("Format", self.codec_combo)
        encoding_form.addRow("Quality preset", self.quality_combo)
        encoding_form.addRow("Effective quality", self.quality_label)
        # Owner's request 77 (SPEED_REPORT.md): effects export on the fast path by default (about 10x faster, within
        # the tolerances the tests hold); the exact per-pixel path stays available as Reference quality.
        self.reference_box = QCheckBox("Reference quality (exact pixels, about 10 times slower)")
        self.reference_box.setChecked(bool(initial.get("reference", False)))
        self.reference_box.setToolTip(
            "Off: effects use the fast export path - colours within 2 levels of 255 of the exact result, scaled or "
            "rotated pictures resampled smoothly - about 10 times faster. On: every pixel exactly as the paused "
            "frames, for masters and comparisons.")
        encoding_form.addRow("Rendering", self.reference_box)
        # Phase E wave 1 (rank 7): the graphics chip encodes, only with an encoder this PC's test confirmed.
        self.fast_export_box = QCheckBox("Fast export (graphics chip)")
        self.fast_export_box.setAccessibleName("Fast export with the graphics chip")
        self.fast_export_box.setChecked(bool(initial.get("fast_export", False)))
        self.fast_export_box.setToolTip("Encodes with the graphics chip's video encoder (Quick Sync, NVENC or AMF), "
                                        "only one that passed the encoder test on this PC. About 2 times faster for "
                                        "H.264 and about 7 times for H.265, a little lower quality per size.")
        encoding_form.addRow("Encoder", self.fast_export_box)
        self.fast_export_hint = ui_kit.hint("")
        self.fast_export_hint.setAccessibleName("Whether Fast export can be used on this PC")
        encoding_form.addRow(self.fast_export_hint)
        # Phase E wave 1 (rank 20): YouTube's published upload settings as one choice.
        self.upload_master_combo = QComboBox()
        self.upload_master_combo.setAccessibleName("Upload master")
        self.upload_master_combo.setToolTip("Exports with the settings YouTube asks for on its upload page: H.264 "
                                            "High, its bitrate for the size and frame rate, closed GOP, AAC 384 "
                                            "kbit/s. Choosing it also sets the size and -14 LUFS; all stay editable.")
        for text, value in UPLOAD_MASTER_CHOICES:
            self.upload_master_combo.addItem(text, value)
        self.allows_1440 = export_defaults.upload_1440_allowed(project)
        if not self.allows_1440:  # R18: shown but not offered, with the reason on the item.
            index = self.upload_master_combo.findData("1440")
            self.upload_master_combo.model().item(index).setEnabled(False)
            self.upload_master_combo.setItemData(index, NO_1440, Qt.ItemDataRole.ToolTipRole)
        chosen_upload = str(initial.get("upload_master") or "off")
        if chosen_upload == "1440" and not self.allows_1440:
            chosen_upload = "1080"
        self.upload_master_combo.setCurrentIndex(max(0, self.upload_master_combo.findData(chosen_upload)))
        encoding_form.addRow("Upload master", self.upload_master_combo)
        self.upload_master_hint = ui_kit.hint("")
        self.upload_master_hint.setAccessibleName("What the Upload master writes")
        encoding_form.addRow(self.upload_master_hint)
        # Brand Kit (addendum r3 section 6): exports can add the project's kit watermark; the project is unchanged.
        self.watermark_box = QCheckBox(f"Add the Brand Kit watermark ({brand_kit_name})" if brand_kit_name else
                                       "Add the Brand Kit watermark (the project has no Brand Kit with a logo)")
        self.watermark_box.setEnabled(bool(brand_kit_name))
        self.watermark_box.setChecked(bool(brand_kit_name) and bool(initial.get("watermark", False)))
        self.watermark_box.setToolTip("The export gets the kit's logo in its corner, size and opacity; the project "
                                      "itself does not change. A watermark already placed by hand is not doubled.")
        encoding_form.addRow("Brand Kit", self.watermark_box)
        # Plan v2 section 6.3 row 6: the loudness target - off, -14, -16 or a custom value (true peak -1 dBTP).
        self.loudness_combo = QComboBox()
        self.loudness_combo.setAccessibleName("Loudness target")
        self.loudness_combo.setToolTip("The loudness the finished sound is brought to, measured as the streaming "
                                       "sites measure it (EBU R128): -14 LUFS for YouTube, Shorts and web video, "
                                       "-16 LUFS for podcasts and talks, or your own value.")
        for text, value in LOUDNESS_CHOICES:
            self.loudness_combo.addItem(text, value)
        self.loudness_spin = QDoubleSpinBox()
        self.loudness_spin.setRange(LOUDNESS_TARGETS[0], LOUDNESS_TARGETS[1])
        self.loudness_spin.setDecimals(1)
        self.loudness_spin.setSingleStep(0.5)
        self.loudness_spin.setSuffix(" LUFS")
        self.loudness_spin.setValue(export_defaults.DEFAULT_LOUDNESS_TARGET)
        self.loudness_spin.setAccessibleName("Custom loudness target in LUFS")
        chosen = initial.get("loudness_target", export_defaults.DEFAULT_LOUDNESS_TARGET)
        if chosen is None:
            self.loudness_combo.setCurrentIndex(self.loudness_combo.findData("off"))
        elif self.loudness_combo.findData(float(chosen)) >= 0:
            self.loudness_combo.setCurrentIndex(self.loudness_combo.findData(float(chosen)))
        else:
            self.loudness_combo.setCurrentIndex(self.loudness_combo.findData("custom"))
            self.loudness_spin.setValue(float(chosen))
        loudness_row = QHBoxLayout()
        loudness_row.addWidget(self.loudness_combo, 1)
        loudness_row.addWidget(self.loudness_spin)
        encoding_form.addRow("Loudness target", loudness_row)
        self.loudness_hint = ui_kit.hint("")
        self.loudness_hint.setAccessibleName("What the loudness target does")
        encoding_form.addRow(self.loudness_hint)
        self.resolution_combo = QComboBox()
        self.resolution_combo.addItems(["Match Sequence", "Custom"])
        self.width_spin, self.height_spin = QSpinBox(), QSpinBox()
        # X9: 1080p, or 2K when the footage is that big (the short side; 1080 x 1920 for 9:16).
        default_width, default_height = export_defaults.default_size(project)
        for spin, value in ((self.width_spin, initial.get("width", default_width)),
                            (self.height_spin, initial.get("height", default_height))):
            spin.setRange(16, 7680)
            spin.setSingleStep(2)
            spin.setValue(value)
        self.width_spin.setAccessibleName("Output width in pixels")
        self.height_spin.setAccessibleName("Output height in pixels")
        dimensions = QHBoxLayout()
        dimensions.addWidget(self.width_spin)
        dimensions.addWidget(QLabel("x"))
        dimensions.addWidget(self.height_spin)
        dimensions.addWidget(QLabel("pixels"))
        dimensions.addStretch()
        encoding_form.addRow("Resolution", self.resolution_combo)
        encoding_form.addRow("Output dimensions", dimensions)
        self.fps_combo = QComboBox()
        self.fps_combo.addItems(["Match Sequence", "Custom", *FRACTIONAL_RATES])
        self.fps_spin = QSpinBox()
        self.fps_spin.setRange(1, 120)
        from frame_rate import frame_rate
        initial_rate = initial.get("fps", export_defaults.default_fps(project))  # X9: the source's frame rate.
        self.fps_spin.setValue(round(frame_rate(initial_rate)))
        self.fps_spin.setSuffix(" fps")
        self.fps_spin.setAccessibleName("Output frame rate")
        fps_row = QHBoxLayout()
        fps_row.addWidget(self.fps_combo)
        fps_row.addWidget(self.fps_spin)
        fps_row.addStretch()
        encoding_form.addRow("Frame rate", fps_row)
        self.effective_label = QLabel()
        self.effective_label.setWordWrap(True)
        self.effective_label.setAccessibleName("Effective output dimensions aspect ratio and FPS")
        encoding_form.addRow("Actual output", self.effective_label)
        self.defaults_hint = ui_kit.hint(export_defaults.describe_defaults(project))
        self.defaults_hint.setAccessibleName("How the starting size and frame rate were chosen")
        encoding_form.addRow(self.defaults_hint)
        self.format_label = QLabel()
        encoding_form.addRow(self.format_label)
        layout.addWidget(encoding_group)

        self.error_label = QLabel()
        self.error_label.setStyleSheet("color: #f09999;")
        self.error_label.setWordWrap(True)
        self.error_label.hide()
        layout.addWidget(self.error_label)
        layout.addStretch()
        buttons = QDialogButtonBox()
        self.export_button = buttons.addButton("Export", QDialogButtonBox.ButtonRole.AcceptRole)
        self.export_button.setDefault(True)
        self.cancel_button = buttons.addButton(QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        custom_dimensions = (self.width_spin.value(), self.height_spin.value()) != (project.width, project.height)
        custom_fps = frame_rate(initial_rate) != project.frame_rate
        self.resolution_combo.setCurrentIndex(1 if custom_dimensions else 0)
        self.fps_combo.setCurrentIndex(1 if custom_fps else 0)
        if custom_fps and str(initial_rate) in FRACTIONAL_RATES:
            self.fps_combo.setCurrentIndex(self.fps_combo.findText(str(initial_rate)))
        self.file_name.textChanged.connect(self._values_changed)
        self.folder.textChanged.connect(self._values_changed)
        self.target_combo.currentTextChanged.connect(self.apply_target)
        for control in (self.quality_combo, self.resolution_combo, self.fps_combo, self.codec_combo,
                        self.loudness_combo):
            control.currentIndexChanged.connect(self._values_changed)
        self.fast_export_box.toggled.connect(self._values_changed)
        self.upload_master_combo.currentIndexChanged.connect(self.apply_upload_master)
        for control in (self.width_spin, self.height_spin, self.fps_spin, self.loudness_spin):
            control.valueChanged.connect(self._values_changed)
        self._values_changed()
        if initial.get("error"):
            self.set_error(str(initial["error"]))

    def settings(self) -> dict:
        filename = self.file_name.text().strip()
        suffix = output_suffix(self.codec_combo.currentData() or "h264")
        if filename and Path(filename).suffix.lower() in _KNOWN_SUFFIXES and Path(filename).suffix.lower() != suffix:
            filename = str(Path(filename).with_suffix(""))
        if filename and not filename.lower().endswith(suffix):
            filename += suffix
        folder = self.folder.text().strip()
        target = Path(folder or ".") / filename
        try:
            output = str(target.expanduser().resolve())
        except (OSError, ValueError):
            output = str(target)
        width, height = (self.project.width, self.project.height) if self.resolution_combo.currentIndex() == 0 else (self.width_spin.value(), self.height_spin.value())
        fps = (self.project.fps if self.fps_combo.currentIndex() == 0 else
               self.fps_spin.value() if self.fps_combo.currentIndex() == 1 else self.fps_combo.currentText())
        return {
            "path": output, "quality": self.quality_combo.currentText(),
            "width": width, "height": height, "fps": fps,
            "overwrite": self._approved_path == output,
            "filename": self.file_name.text(), "folder": self.folder.text(),
            "range": self.range_combo.currentData() or "all",
            "codec": self.codec_combo.currentData() or "h264",
            "reference": self.reference_box.isChecked(),
            "watermark": self.watermark_box.isChecked(),
            "loudness_target": self.loudness_target(),
            **self.encoder_settings(codec=self.codec_combo.currentData() or "h264"),
        }

    def upload_master(self) -> str:
        """ "off", "1080", "1440" or "whatsapp": the Upload master choice, "off" for any format but H.264. "1440"
        only for footage of 1440p or more (R18): otherwise it is "1080"."""
        if (self.codec_combo.currentData() or "h264") != "h264":
            return "off"
        choice = str(self.upload_master_combo.currentData() or "off")
        if choice == "1440" and not self.allows_1440:
            return "1080"
        return choice

    def fast_export_choice(self, codec: str | None = None) -> dict:
        """export_defaults.fast_export_choice for the current format and this PC's encoder test."""
        return export_defaults.fast_export_choice(self.hardware_record,
                                                  codec or self.codec_combo.currentData() or "h264")

    def encoder_settings(self, *, codec: str) -> dict:
        """The settings' encoder part: "fast_export" and "video_encoder" (a hardware encoder ONLY when this PC's test
        confirmed it and the Upload master is off), "upload_master" and "true_peak_db" (-1.5 dBTP for the Upload
        master, else the export's usual ceiling)."""
        upload = self.upload_master()
        choice = self.fast_export_choice(codec)
        fast = self.fast_export_box.isChecked() and choice["available"] and upload == "off"
        return {"fast_export": fast, "video_encoder": choice["encoder"] if fast else None, "upload_master": upload,
                "true_peak_db": (export_defaults.UPLOAD_MASTER_TRUE_PEAK_DB if upload != "off" else
                                 LOUDNESS_TRUE_PEAK_DB)}

    def apply_upload_master(self, _index=None) -> None:
        """Choosing an Upload master fills H.264, its size (by the sequence's shape; 720p for WhatsApp) and -14
        LUFS; all stay editable. Choosing Off changes nothing else."""
        choice = self.upload_master_combo.currentData()
        if choice in UPLOAD_VALUES:
            self.codec_combo.setCurrentIndex(self.codec_combo.findData("h264"))
            if choice == "whatsapp":
                width, height = export_defaults.whatsapp_size(self.project)
            else:
                width, height = export_defaults.upload_master_size(self.project, prefer_1440=choice == "1440")
            if (width, height) == (self.project.width, self.project.height):
                self.resolution_combo.setCurrentIndex(0)
            else:
                self.resolution_combo.setCurrentIndex(1)
                self.width_spin.setValue(width)
                self.height_spin.setValue(height)
            self.loudness_combo.setCurrentIndex(self.loudness_combo.findData(export_defaults.UPLOAD_MASTER_LOUDNESS))
        self._values_changed()

    def loudness_target(self) -> float | None:
        """The loudness the export is brought to (LUFS), or None for Off."""
        choice = self.loudness_combo.currentData()
        if choice == "off":
            return None
        if choice == "custom":
            return round(float(self.loudness_spin.value()), 1)
        return float(choice)

    def apply_target(self, name: str) -> None:
        if name == WHATSAPP_PRESET:  # R17: the WhatsApp setting fills H.264, 720p and the size limit.
            self.quality_combo.setCurrentText("High")
            self.upload_master_combo.setCurrentIndex(self.upload_master_combo.findData("whatsapp"))
            self.apply_upload_master()
            return
        target = EXPORT_TARGETS.get(name)
        if not target:
            return
        self.quality_combo.setCurrentText(target["quality"])
        self.codec_combo.setCurrentIndex(self.codec_combo.findData(target["codec"]))
        if target["size"] is None or tuple(target["size"]) == (self.project.width, self.project.height):
            self.resolution_combo.setCurrentIndex(0)
        else:
            self.resolution_combo.setCurrentIndex(1)
            self.width_spin.setValue(target["size"][0])
            self.height_spin.setValue(target["size"][1])
        self._values_changed()

    def _values_changed(self, _value=None):
        self._approved_path = None
        sound_only = self.codec_combo.currentData() in SOUND_EXPORTS
        match_resolution = self.resolution_combo.currentIndex() == 0
        # Picture settings do not apply to a sound-only file; their values are kept for later.
        for control in (self.quality_combo, self.resolution_combo, self.fps_combo, self.reference_box):
            control.setEnabled(not sound_only)
        self.watermark_box.setEnabled(not sound_only and bool(self._brand_kit_name))
        self.width_spin.setEnabled(not sound_only and not match_resolution)
        self.height_spin.setEnabled(not sound_only and not match_resolution)
        self.fps_spin.setEnabled(not sound_only and self.fps_combo.currentIndex() == 1)
        self.loudness_spin.setEnabled(self.loudness_combo.currentData() == "custom")
        target = self.loudness_target()
        self.loudness_hint.setText(LOUDNESS_OFF_HINT if target is None else
                                   LOUDNESS_ON_HINT.format(target=target, peak=LOUDNESS_TRUE_PEAK_DB))
        values = self.settings()
        self.output_path_label.setText(values["path"] if self.file_name.text().strip() else "Choose an output filename.")
        preset = EXPORT_PRESETS[values["quality"]]
        upload = values["upload_master"]
        self.upload_master_combo.setEnabled(values["codec"] == "h264")
        self.quality_combo.setEnabled(not sound_only and upload == "off")
        choice = self.fast_export_choice(values["codec"])
        self.fast_export_box.setEnabled(not sound_only and choice["available"] and upload == "off")
        if sound_only:
            self.fast_export_hint.setText("Not used for sound-only files.")
        elif upload == "whatsapp" and choice["available"]:
            self.fast_export_hint.setText("Not used for WhatsApp: the software encoder keeps each file's size exact.")
        elif upload != "off" and choice["available"]:
            self.fast_export_hint.setText("Not used with the Upload master: it uses the software encoder so every "
                                          "setting follows YouTube's page.")
        else:
            self.fast_export_hint.setText(choice["note"])
        if upload == "whatsapp":
            upload_hint = export_defaults.describe_whatsapp(self.project, values)
        elif upload != "off":
            upload_hint = export_defaults.describe_upload_master(values["width"], values["height"], values["fps"])
            if self.upload_master_combo.currentData() == "1440" and not self.allows_1440:
                upload_hint += " " + NO_1440
        elif values["codec"] == "h264":
            upload_hint = ("Off. Choose it for a YouTube upload (the settings YouTube asks for on its upload page) "
                           "or for a WhatsApp group.")
        else:
            upload_hint = "Only for H.264 (YouTube's upload page and WhatsApp ask for H.264)."
        self.upload_master_hint.setText(upload_hint)
        if sound_only:
            label = SOUND_EXPORTS[values["codec"]]["label"]
            self.quality_label.setText("Not used: sound-only formats have their own fixed quality")
            self.format_label.setText(f"{label}, stereo, 48 kHz. Only the sound is exported (no picture); volume keys, "
                                      "fades, audio effects and buses are included.")
            self.effective_label.setText("Sound only  |  stereo  |  48 kHz")
            return
        if values["codec"] == "prores422hq":
            self.quality_label.setText("ProRes 422 HQ (visually lossless 10-bit 4:2:2, large files); quality setting not used")
            self.format_label.setText("ProRes 422 HQ / PCM stereo .mov intermediate, Rec.709. Enabled timeline effects are included.")
        elif values["codec"] == "prores4444":
            self.quality_label.setText("ProRes 4444 (visually lossless, large files); quality setting not used")
            self.format_label.setText("ProRes 4444 + alpha / PCM stereo .mov: empty areas stay transparent "
                                      "(no black background). Enabled timeline effects are included.")
        else:
            codec = "H.265" if values["codec"] == "hevc" else "H.264"
            if upload == "whatsapp":
                self.quality_label.setText("Set by the WhatsApp setting: a bitrate that keeps each file under "
                                           f"{export_defaults.WHATSAPP_FILE_MB} MB (the quality preset is not used)")
            elif upload != "off":
                rate = export_defaults.upload_bitrate_mbps(values["width"], values["height"], values["fps"])
                self.quality_label.setText(f"Set by the Upload master: {rate:g} Mbit/s variable bitrate (the quality "
                                           "preset is not used)")
            elif values["fast_export"]:
                self.quality_label.setText(f"{hardware.LABELS[values['video_encoder']]} constant quality "
                                           "(the graphics chip's own scale; the quality preset is not used)")
            else:
                self.quality_label.setText(preset["description"].replace("H.264", codec) + "; variable bitrate")
            self.format_label.setText(f"{codec} / AAC stereo, 48 kHz, Rec.709 SDR. Enabled timeline effects are included.")
        divisor = math.gcd(values["width"], values["height"])
        aspect = f"{values['width']//divisor}:{values['height']//divisor}"
        self.effective_label.setText(f"{values['width']} x {values['height']} pixels  |  {aspect}  |  {values['fps']} fps")

    def browse(self):
        codec = self.codec_combo.currentData() or "h264"
        suffix = output_suffix(codec)
        selected, _filter = QFileDialog.getSaveFileName(
            self, "Choose Output", self.settings()["path"],
            f"{codec.upper()} sound (*{suffix})" if codec in SOUND_EXPORTS else
            "QuickTime ProRes (*.mov)" if codec in QUICKTIME_CODECS else "MP4 video (*.mp4)",
            # Use the Windows native save dialog. Final overwrite approval is
            # requested here in Export settings when Export is clicked.
            options=QFileDialog.Option.DontConfirmOverwrite,
        )
        if selected:
            target = Path(selected)
            self.folder.setText(str(target.parent))
            self.file_name.setText(target.name)

    def set_error(self, text: str):
        self.error_label.setText(text)
        self.error_label.setVisible(bool(text))

    def accept(self):
        try:
            filename = self.file_name.text().strip()
            if not filename or _INVALID_NAME.search(filename) or filename.endswith((".", " ")):
                raise ValueError("Enter a valid filename without folder separators or reserved characters.")
            if filename.split(".")[0].upper() in _RESERVED_NAMES:
                raise ValueError("That filename is reserved by Windows. Choose a different name.")
            if not self.folder.text().strip():
                raise ValueError("Choose a destination folder.")
            values = self.settings()
            target = Path(values["path"])
            if (self._exports_folder is not None and not target.parent.exists()
                    and os.path.normcase(str(target.parent)) == os.path.normcase(str(self._exports_folder.resolve()))):
                # X9: an unsaved project's exports go to Documents\Cutroom Exports, made the first time it is used.
                target.parent.mkdir(parents=True, exist_ok=True)
            if not target.parent.is_dir():
                raise ValueError("The destination folder does not exist. Use Browse to choose an existing folder.")
            if target.exists() and not target.is_file():
                raise ValueError("The output path is a folder. Choose a different filename.")
            if values["codec"] not in SOUND_EXPORTS and (values["width"] % 2 or values["height"] % 2):
                raise ValueError("H.264 output width and height must both be even pixel values.")
            if values["quality"] not in EXPORT_PRESETS:
                raise ValueError("Choose one of the available quality presets.")
            key = os.path.normcase(str(target.resolve()))
            if self.project_path is not None and os.path.normcase(str(self.project_path.resolve())) == key:
                raise ValueError("The output cannot replace the project file. Choose another filename or folder.")
            for source in self.project.sources:
                if source.media_type == "Graphic":
                    continue
                source_path = Path(source.path)
                same = os.path.normcase(str(source_path.resolve())) == key
                if not same and source_path.exists() and target.exists():
                    same = os.path.samefile(source_path, target)
                if same:
                    raise ValueError("The output cannot replace source media. Choose another filename or folder.")
            # Check the actual folder's write permission before an expensive
            # render; the temporary permission probe is removed immediately.
            with tempfile.TemporaryFile(dir=target.parent):
                pass
            if target.exists():
                # X9: never overwrite without asking; "Keep both" exports as "Name (2).mp4", "Name (3).mp4", ...
                taken = [source.path for source in self.project.sources if source.path]
                if self.project_path is not None:
                    taken.append(str(self.project_path))
                kept = export_defaults.keep_both_path(target, [Path(path).resolve() for path in taken])
                answer = ask_existing_output(self, target, kept)
                if answer == "cancel":
                    return
                if answer == "keep":
                    self.file_name.setText(kept.name)  # Clears any earlier approval (_values_changed).
                    self._approved_path = None
                else:
                    self._approved_path = str(target)
            else:
                self._approved_path = None
            self.set_error("")
        except (OSError, ValueError) as error:
            self.set_error(str(error) + "\nCorrect the destination or settings and try again.")
            return
        super().accept()
