import gc, os, shutil, sys, tempfile, time
from copy import deepcopy
from pathlib import Path
os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, r"C:\Users\User\VideoEditor")
from PySide6.QtWidgets import QApplication
app = QApplication([])
from main_window import MainWindow
from effects import new_effect
from project import Clip
import media_engine as engine
root = Path(tempfile.mkdtemp()); src = root / "s.mp4"; shutil.copyfile(r"C:\Users\User\VideoEditor\test_media\sample_video.mp4", src)
s = engine.probe_media(src)
w = MainWindow(data_dir=root / "a", offer_recovery=False); w.show(); app.processEvents()
p = deepcopy(w.editor.project); p.width, p.height, p.fps = s.width, s.height, 30; p.sources = [s]
track = next(t.id for t in p.tracks if t.kind == "Video")
p.clips = [Clip(f"c{i}", s.id, track, i*18000, (i*7919) % 290000, 18000, [new_effect("color"), new_effect("transform")]) for i in range(200)]
w._replace_project(p, saved=True); app.processEvents(); w._mode = "timeline"
# build undo history like a real session
for k in range(40):
    c = w.editor.project.clips[k]; w._edit(lambda c=c, k=k: w.editor.update_effect(c.id, c.effects[0].id, {"exposure": -.01*k}))
pauses = []; start = {}
def cb(phase, info):
    if phase == "start": start["t"] = time.perf_counter()
    elif info["generation"] == 2: pauses.append(round((time.perf_counter()-start["t"])*1000, 1))
gc.callbacks.append(cb)
ts = []
for k in range(60):
    t = time.perf_counter(); w._seek_timeline((k * 977_000) % 3_590_000); ts.append(round((time.perf_counter()-t)*1000, 1))
    for _ in range(10): app.processEvents(); time.sleep(.003)
print("seek ms max", max(ts), "p95", sorted(ts)[int(.95*len(ts))], "median", sorted(ts)[len(ts)//2])
print("gen2 collections", len(pauses), "ms", pauses[:12])
print("objects tracked", len(gc.get_objects()))
w.live_preview.stop(); w.editor.mark_saved(); w.close()
