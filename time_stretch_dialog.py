"""Speed Up Quiet Parts (Editing Tools): the selected talk clip's pauses play faster instead of being cut.

The pauses come from pause_cleanup.find_pauses (the speech map, with the handles it keeps around speech); the
dialog lists them with the reason each was found, a speed (2-4x) and the sound engine of the fast parts
(time_stretch: the pitch kept by atempo or Rubber Band, or the pitch following the speed). Only the ticked
pauses change, through the registered command timeline.speed_up_many (Editor.speed_up_ranges), in one undo; the
status bar says how much time was saved. main_window.speed_up_quiet_parts_dialog calls speed_up_quiet_parts().

Room tone (pause_cleanup, Phase E wave 3 batch Q): the same job that finds the pauses also learns the recording's
room tone (pauses_and_room_tone), so both review dialogs - this one and Find Pauses (main_window._review_pauses) -
offer "Fill cut pauses with room tone" (room_tone_box; ticked by default for talks: pause_cleanup.room_tone_default).
Ticked, the joins get a short faded room-tone clip on the Room tone track in the SAME undo as the cut or speed-up;
unticked, or when no room tone could be learnt (the box is greyed and says why), nothing else changes and the
learnt WAV is deleted again (discard_room_tone).
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout, QLabel,
                               QListWidget, QListWidgetItem, QVBoxLayout)

import time_stretch
from ui_kit import hint

DEFAULT_SPEED = 4.0
SPEED_RANGE = (2.0, time_stretch.QUIET_SPEED_LIMITS[1])
ROOM_TONE_FOLDER = "room tone"  # In the app's data folder, when the media's folder cannot be written.


def pauses_and_room_tone(snapshot, clip_id: str, fallback_folder, cancel=None, progress=None):
    """The worker of Find Pauses and Speed Up Quiet Parts: the clip's pauses (pause_cleanup.find_pauses), then its
    room tone learnt to a new WAV (pause_cleanup.learn_room_tone, next to the media, else ``fallback_folder``).
    Returns (pauses, room): room is the room tone's Source, or the plain reason it could not be learnt (the cut
    still works without it). Nothing is learnt when there are no pauses. A cancel stops both."""
    import media_engine as engine
    import pause_cleanup
    ranges = pause_cleanup.find_pauses(snapshot, clip_id, cancel_event=cancel)
    if not ranges:
        return ranges, ""
    path = None
    try:
        path = pause_cleanup.learn_room_tone(snapshot, clip_id, fallback_folder=fallback_folder, cancel_event=cancel,
                                             progress=progress)
        return ranges, engine.probe_media(path)
    except engine.RenderCancelled:
        _remove(path)
        raise
    except (ValueError, OSError, engine.MediaError) as error:
        _remove(path)
        return ranges, str(error) or pause_cleanup.NO_ROOM_TONE


def _remove(path) -> None:
    if path:
        try:
            Path(path).unlink(missing_ok=True)
        except OSError:
            pass


def discard_room_tone(room) -> None:
    """Delete a learnt room-tone WAV that was not used (the dialog cancelled, the box unticked)."""
    if room is not None and not isinstance(room, str):
        _remove(getattr(room, "path", ""))


def room_tone_box(project, clip_id, room) -> tuple[QCheckBox, QLabel | None]:
    """The "Fill cut pauses with room tone" tick: ticked by default for talks (pause_cleanup.room_tone_default) when
    a room tone was learnt; greyed and unticked, with the reason under it, when none could be."""
    import pause_cleanup
    box = QCheckBox(pause_cleanup.ROOM_TONE_OPTION)
    box.setToolTip(pause_cleanup.ROOM_TONE_TIP)
    learnt = room is not None and not isinstance(room, str)
    default = False
    if learnt and clip_id:
        try:
            default = pause_cleanup.room_tone_default(project, clip_id)
        except (KeyError, ValueError, AttributeError):
            default = False
    box.setChecked(learnt and default)
    box.setEnabled(learnt)
    note = None
    if not learnt:
        reason = room if isinstance(room, str) and room else pause_cleanup.NO_ROOM_TONE
        box.setToolTip(reason)
        note = hint(reason)
    return box, note


def speed_up_quiet_parts(window) -> None:
    """Find the selected clip's pauses and learn its room tone on a worker, then review them
    (review_quiet_parts)."""
    clip = window._selected_clip()
    if window.job:
        window.statusBar().showMessage("Wait for the current job before finding pauses.")
        return
    if not clip:
        window.statusBar().showMessage("Select a talking clip with sound to speed up its pauses.")
        return
    from project import Project
    snapshot = Project.from_dict(window.editor.project.to_dict())
    clip_id, revision = clip.id, window.editor.revision
    folder = Path(window.data_dir) / ROOM_TONE_FOLDER
    window._start_job(lambda cancel, progress: pauses_and_room_tone(snapshot, clip_id, folder, cancel, progress),
                      lambda found: review_quiet_parts(window, found[0], revision, clip_id=clip_id, room=found[1]),
                      "Finding pauses", "pauses")


def _sound_engine_combo() -> QComboBox:
    combo = QComboBox()
    for name in time_stretch.available_sound_engines():
        combo.addItem(time_stretch.SOUND_ENGINE_LABELS[name], name)
    combo.setCurrentIndex(max(0, combo.findData(time_stretch.default_sound_engine())))
    combo.setToolTip("How the sound of the fast parts is stretched. Rubber Band keeps speech clearest and is "
                     "listed when this FFmpeg has it; the choice is kept for every sped clip of this session.")
    return combo


def review_quiet_parts(window, ranges, revision: int, *, clip_id: str | None = None, room=None) -> None:
    """The review dialog: tick the pauses to speed up, choose the speed and the sound engine and whether the joins
    get room tone (``room``: pauses_and_room_tone's), apply (one undo for all of it)."""
    from preview_widget import time_text
    if revision != window.editor.revision:
        discard_room_tone(room)
        window.statusBar().showMessage("The timeline changed while pauses were analysed. "
                                       "Run Speed Up Quiet Parts again.")
        return
    if not ranges:
        window.statusBar().showMessage("No pauses longer than 0.6 s were found in the selected clip.")
        return
    dialog = QDialog(window)
    dialog.setWindowTitle("Speed Up Quiet Parts")
    layout = QVBoxLayout(dialog)
    import pause_cleanup
    intro = QLabel(f"Ticked pauses play faster instead of being cut: every unlocked track is split at their edges, "
                   f"the part inside gets the speed and what follows moves up. The speech stays as it is "
                   f"({pause_cleanup.KEEP_AFTER_SPEECH_MS} ms is kept after speech and "
                   f"{pause_cleanup.KEEP_BEFORE_SPEECH_MS} ms before it). One undo restores all.")
    intro.setWordWrap(True)
    layout.addWidget(intro)
    listing = QListWidget()
    reasons = list(getattr(ranges, "why", []))  # pause_cleanup.find_pauses says why each pause was found.
    for index, (start, end) in enumerate(ranges):
        why = reasons[index] if index < len(reasons) else ""
        item = QListWidgetItem(f"{time_text(start)}  to  {time_text(end)}   ({(end - start) / 1000:.2f} s)"
                               + (f"   {why}" if why else ""))
        item.setToolTip(why)
        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        item.setCheckState(Qt.CheckState.Checked)
        item.setData(Qt.ItemDataRole.UserRole, (start, end))
        listing.addItem(item)
    listing.itemDoubleClicked.connect(lambda item: window._seek(item.data(Qt.ItemDataRole.UserRole)[0])
                                      if hasattr(window, "_seek") else None)
    layout.addWidget(listing)
    form = QFormLayout()
    spin = QDoubleSpinBox()
    spin.setRange(*SPEED_RANGE)
    spin.setSingleStep(0.5)
    spin.setDecimals(1)
    spin.setSuffix("x")
    spin.setValue(DEFAULT_SPEED)
    spin.setToolTip("How much faster the pauses play. 4x turns a 2 s pause into half a second.")
    form.addRow("Speed of the pauses", spin)
    combo = _sound_engine_combo()
    form.addRow("Sound of the fast parts", combo)
    layout.addLayout(form)
    layout.addWidget(hint("A music track under the talk is sped up too, so it stays in sync; lock it to leave it "
                          "alone. The picture of a fast part drops frames (exact and cheap)."))
    room_box, room_note = room_tone_box(window.editor.project, clip_id, room)
    layout.addWidget(room_box)
    if room_note is not None:
        layout.addWidget(room_note)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Speed up ticked pauses")
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    window._quiet_parts_dialog = (dialog, listing, spin, combo)
    window._quiet_parts_room_tone = room_box
    if dialog.exec() != QDialog.DialogCode.Accepted:
        discard_room_tone(room)
        window.statusBar().showMessage("Pauses kept. Nothing was changed.")
        return
    chosen = [listing.item(i).data(Qt.ItemDataRole.UserRole) for i in range(listing.count())
              if listing.item(i).checkState() == Qt.CheckState.Checked]
    if not chosen:
        discard_room_tone(room)
        window.statusBar().showMessage("No pauses ticked. Nothing was changed.")
        return
    speed = round(spin.value(), 2)
    time_stretch.set_default_sound_engine(combo.currentData() or "atempo")
    fill = room if room_box.isEnabled() and room_box.isChecked() else None
    if fill is None:
        discard_room_tone(room)
    saved, filled, notes = [], [], []

    def apply() -> None:
        import command_layer
        from pause_cleanup import joins_after_speed_up
        with command_layer.group(window.editor, "Speed Up Quiet Parts"):  # The speed-ups and the room tone: ONE undo.
            saved.append(window.editor.speed_up_ranges(chosen, speed))
            if fill is not None:
                try:
                    filled.append(window.editor.fill_room_tone(fill, joins_after_speed_up(chosen, speed)))
                except ValueError as error:  # No sound cut at the joins: the speed-ups stay.
                    notes.append(str(error))
    if window._edit(apply):
        message = f"Sped up {len(chosen)} pauses {speed:g}x: saved {saved[0] / 1000:.1f} s. The speech is untouched."
        if filled:
            message += f" Room tone fills {filled[0]} join{'s' if filled[0] != 1 else ''} (Room tone track)."
        elif fill is not None:
            discard_room_tone(fill)
            message += " No room tone was added: " + (notes[0] if notes else "no join needed it.")
        window.statusBar().showMessage(message + " One undo restores them.")
    elif fill is not None:
        discard_room_tone(fill)
