"""Native motion-tools workflow with real modal controls and a muted player."""
import argparse
import json
import os
from pathlib import Path
import tempfile
import time


def main(output):
    if os.name != "nt":
        raise RuntimeError("Native Windows required.")
    os.environ["QT_QPA_PLATFORM"] = "windows"
    from PySide6.QtCore import Qt, QTimer
    from PySide6.QtWidgets import QApplication
    from main_window import MainWindow
    from effects_panel import GraphicDialog
    from layer_dialogs import GroupDialog
    from curve_editor import CurveDialog
    from project_store import save_project, load_project
    app = QApplication([])
    if app.platformName() != "windows":
        raise RuntimeError("Native Windows platform unavailable.")
    with tempfile.TemporaryDirectory(prefix="cutroom-native-motion-") as directory:
        root = Path(directory)
        window = MainWindow(data_dir=root / "app", offer_recovery=False)
        window.resize(1350, 950)
        window.preview.audio.setVolume(0)
        window.show()
        errors, frames = [], []
        window.preview.playbackError.connect(errors.append)
        window.preview.video_sink.videoFrameChanged.connect(lambda f: frames.append(f.startTime()) if f.isValid() else None)
        modal_checks = []
        def modal(kind, configure, action):
            failure = []
            def fill():
                try:
                    dialog = app.activeModalWidget()
                    if not isinstance(dialog, kind):
                        raise RuntimeError("Expected native dialog: "+kind.__name__)
                    configure(dialog)
                    modal_checks.append(kind.__name__)
                    if isinstance(dialog, CurveDialog):
                        dialog.grab().save(str(output.with_name(output.stem+"-curve.png")))
                    dialog.accept()
                except Exception as error:
                    failure.append(str(error))
                    if app.activeModalWidget():
                        app.activeModalWidget().reject()
            QTimer.singleShot(150, fill)
            action()
            if failure:
                raise RuntimeError(str(failure))
        try:
            window.editor.set_sequence_settings(width=160, height=90, fps=10)
            window._refresh()
            def path(dialog):
                dialog.name.setText("Bezier card")
                dialog.track.setCurrentIndex(dialog.track.findData("v1"))
                dialog.start.setValue(0)
                dialog.duration.setValue(1)
                for name, value in (("x", 8), ("y", 12), ("width", 65), ("height", 50), ("stroke_width", 1)):
                    dialog.numbers[name].setValue(value)
            modal(GraphicDialog, path, lambda: window.add_graphic("path"))
            vector_id = window.timeline.selected_clip_id
            def text(dialog):
                dialog.name.setText("Editable title")
                dialog.text.setPlainText("Motion Title")
                dialog.track.setCurrentIndex(dialog.track.findData("v2"))
                dialog.start.setValue(0)
                dialog.duration.setValue(1)
                dialog.italic.setChecked(True)
                for name, value in (("x", 75), ("y", 18), ("width", 80), ("height", 40), ("font_size", 12), ("stroke_width", .5)):
                    dialog.numbers[name].setValue(value)
            modal(GraphicDialog, text, lambda: window.add_graphic("text"))
            def group(dialog):
                dialog.name.setText("Animated title group")
                for i in range(dialog.layers.count()):
                    dialog.layers.item(i).setCheckState(Qt.CheckState.Checked)
            modal(GroupDialog, group, window.create_visual_group)
            group_id = window.timeline.selected_clip_id
            effect_id = window.editor.project.clip(group_id).effects[0].id
            window.editor.set_keyframe(group_id, effect_id, "rotation", 0, 0)
            window.editor.set_keyframe(group_id, effect_id, "rotation", 1000, 12)
            window._refresh()
            panel = window.effects_panel
            panel.key_param.setCurrentIndex(panel.key_param.findData("rotation"))
            panel.key_table.selectRow(0)
            modal(CurveDialog, lambda dialog: dialog.set_values([.42, 0, .58, 1]), panel.curve_button.click)
            mask = window.editor.add_effect(vector_id, "mask")
            window.editor.set_keyframe(vector_id, mask, "x", 0, -.1)
            window.editor.set_keyframe(vector_id, mask, "x", 1000, .2)
            window._refresh()
            snapshot = window.editor.project.to_dict()
            save_project(window.editor.project, root / "motion.cutroom.json")
            loaded = load_project(root / "motion.cutroom.json")
            # load_project's public result is a Project.
            if loaded.to_dict() != snapshot:
                raise RuntimeError("Motion project roundtrip changed data.")
            window.editor.reset(loaded)
            window._refresh()
            window.timeline_in_spin.setValue(0)
            window.timeline_out_spin.setValue(.8)
            window.apply_timeline_range()
            window.range_button.click()
            deadline = time.monotonic()+60
            while window.job or len(frames) < 5:
                app.processEvents()
                time.sleep(.01)
                if time.monotonic() > deadline:
                    raise RuntimeError("Motion playback timed out: "+str(errors)+"; "+window.range_status.text())
            window.preview.player.pause()
            window.grab().save(str(output.with_suffix(".png")))
            report = {"platform": app.platformName(), "native_dialogs": modal_checks,
                "groups": sum(c.is_group for c in loaded.clips), "path_nodes": len(loaded.source(loaded.clip(vector_id).source_id).graphic.path_points),
                "cubic_curve": loaded.clip(group_id).effects[0].keyframes["rotation"][0].curve,
                "animated_mask": bool(loaded.clip(vector_id).effects[0].keyframes["x"]),
                "project_roundtrip_exact": True, "valid_video_frames": len(frames), "errors": errors,
                "muted": True, "human_visual_audio_acceptance": "pending", "range_status": window.range_status.text()}
            if errors:
                raise RuntimeError(str(errors))
        finally:
            window.editor.mark_saved()
            window.close()
            app.processEvents()
    with output.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, indent=2)
        stream.write("\n")
    print(json.dumps(report), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists() or args.output.with_suffix(".png").exists():
        parser.error("Use fresh artifact paths.")
    main(args.output)
