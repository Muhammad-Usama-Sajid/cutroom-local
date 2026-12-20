"""cProfile one effect edit / seek / window construction on a 300-clip project.

Run: .\.venv\Scripts\python.exe -B benchmarks\edit_path_profile.py  (uses test_media/sample_video.mp4 copied to Temp)
"""
import cProfile, io, os, pstats, shutil, sys, tempfile, time
from copy import deepcopy
from pathlib import Path
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, r"C:\Users\User\VideoEditor")
from PySide6.QtWidgets import QApplication
app = QApplication([])
t0 = time.perf_counter()
pr0 = cProfile.Profile(); pr0.enable()
from main_window import MainWindow
from project import Clip
pr0.disable()
print("import main_window ms", round((time.perf_counter()-t0)*1000, 1))
root = Path(tempfile.mkdtemp(prefix="cutroom-prof-"))
src = root / "source.mp4"; shutil.copyfile(r"C:\Users\User\VideoEditor\test_media\sample_video.mp4", src)
t = time.perf_counter()
pr1 = cProfile.Profile(); pr1.enable()
w = MainWindow(data_dir=root / "appdata", offer_recovery=False)
pr1.disable()
print("construct ms", round((time.perf_counter()-t)*1000, 1))
w.show(); app.processEvents()
w._error = lambda *a: print("ERR", a)
w.import_files([src])
while w.job: app.processEvents(); time.sleep(.003)
s = w.editor.project.sources[0]
def setup():
    e = w.editor
    track = next(t.id for t in e.project.tracks if t.kind == "Video")
    for i in range(300):
        cid = e.add_clip(s.id, track, i*1000, 30000 + (i % 200)*1000, 1000)
        if i == 0:
            for kind in ("blur", "color", "transform"):
                e.add_effect(cid, kind)
w.live_preview.request = lambda *a, **k: 0  # isolate UI cost from render
w._edit(setup)
w._mode = "timeline"
clip = w.editor.project.clips[150]
w.timeline.set_selected(clip.id)
app.processEvents()
w.editor.add_effect(clip.id, "color")
w._refresh()
eff = w.editor.project.clip(clip.id).effects[-1].id
pr = cProfile.Profile()
times = []
for k in range(5):
    t = time.perf_counter()
    pr.enable()
    w._edit(lambda: w.editor.update_effect(clip.id, eff, {"exposure": -.1*k}))
    pr.disable()
    times.append((time.perf_counter()-t)*1000)
    app.processEvents()
print("edit ms", [round(x, 1) for x in times])
seek = []
for k in range(5):
    t = time.perf_counter(); w._seek_timeline(1000 + 37*k); seek.append((time.perf_counter()-t)*1000)
print("seek ms", [round(x, 1) for x in seek])
slider = []
for k in range(5):
    t = time.perf_counter()
    w._preview_edit(lambda ed, k=k: ed.update_effect(clip.id, eff, {"exposure": -.05*k}))
    slider.append((time.perf_counter()-t)*1000)
print("slider ms", [round(x, 1) for x in slider])
for name, p, n in (("EDIT", pr, 28), ("CONSTRUCT", pr1, 18), ("IMPORT", pr0, 12)):
    out = io.StringIO(); pstats.Stats(p, stream=out).sort_stats("cumulative").print_stats(n); print("=====", name); print(out.getvalue()[-6000:])
w.editor.mark_saved(); w.close()
