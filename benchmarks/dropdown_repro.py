import os, shutil, sys, tempfile, time
from pathlib import Path
os.environ["QT_QPA_PLATFORM"] = "windows"
sys.path.insert(0, r"C:\Users\User\VideoEditor")
from PySide6.QtWidgets import QApplication, QComboBox, QMessageBox
app = QApplication([])
import main
main.configure_application(app)
from main_window import MainWindow
QMessageBox.exec = lambda self: QMessageBox.StandardButton.Ok

def pump(s, until=None):
    end = time.perf_counter() + s
    while time.perf_counter() < end:
        app.processEvents()
        if until and until(): return
        time.sleep(.005)

root = Path(tempfile.mkdtemp())
src = root / "s.mp4"; shutil.copyfile(r"C:\Users\User\VideoEditor\test_media\sample_video.mp4", src)
w = MainWindow(data_dir=root / "appdata", offer_recovery=False); w.resize(1366, 768); w.show(); pump(.5)
w.import_files([src]); pump(30, lambda: w.job is None)
s = w.editor.project.sources[0]
track = next(t.id for t in w.editor.project.tracks if t.kind == "Video")
def setup():
    c = w.editor.add_clip(s.id, track, 0, 30000, 3000); w.editor.add_effect(c, "mask"); w.editor.add_effect(c, "transform")
w._edit(setup)
clip = w.editor.project.clips[0]
w.timeline.set_selected(clip.id); w._mode = "timeline"; w.left_tabs.setCurrentIndex(1)
w._seek_timeline(1000); pump(10, lambda: w.live_preview.job is None and w.live_preview.pending is None); pump(.5)
w.quality_combo.setCurrentIndex(1)
w.prepare_timeline(autoplay=False); pump(120, lambda: w.job is None); pump(1.0)
print("player source loaded:", bool(w.preview.player.source().toString()), "rev", w._preview_revision == w.editor.revision)
panel = w.effects_panel
combos = {"kind_combo": panel.kind_combo, "key_param": panel.key_param}
for i, cb in enumerate(c for c in panel.findChildren(QComboBox) if c not in combos.values()):
    combos[f"other{i}:{cb.currentText()}"] = cb
events = {
    "edit after prepared": lambda: (w._edit(lambda: w.editor.update_effect(clip.id, w.editor.project.clip(clip.id).effects[1].id, {"opacity": .9})), pump(.4)),
    "re-prepare then edit": lambda: (w.prepare_timeline(autoplay=False), pump(60, lambda: w.job is None), pump(.5), w._edit(lambda: w.editor.update_effect(clip.id, w.editor.project.clip(clip.id).effects[1].id, {"opacity": .8})), pump(.4)),
    "idle 1.5 s": lambda: pump(1.5),
    "live frame after seek": lambda: (w._seek_timeline(1400), pump(10, lambda: w.live_preview.job is None and w.live_preview.pending is None), pump(.3)),
    "refresh": lambda: (w._refresh(), pump(.3)),
    "update_playhead same": lambda: (panel.update_playhead(w._playhead_ms), pump(.2)),
    "autosave": lambda: (w.autosave(), pump(.3)),
    "playback ticks": lambda: [ (panel.update_playhead(1000 + 33*k), app.processEvents(), pump(.03)) for k in range(15)],
    "preview_position ticks": lambda: [ (w._preview_position(1000 + 33*k), pump(.03)) for k in range(15)],
}
for name, cb in combos.items():
    if not cb.isVisible() or not cb.isEnabled():
        print(name, "not visible/enabled"); continue
    for label, event in events.items():
        cb.showPopup(); pump(.3)
        opened = cb.view().isVisible()
        event()
        print(f"{name:28s} {label:24s} opened={opened} still_open={cb.view().isVisible()}")
        cb.hidePopup(); pump(.1)
w.live_preview.stop(); w.editor.mark_saved(); w.close()
