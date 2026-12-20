"""Text titles outside the window (headless.ensure_qt): a job from the command line or the MCP server's worker
(headless.run_job: export) and the MCP server's cutroom_frame draw a project's text graphics with Qt, so they make
Qt's offscreen application, with Cutroom's own fonts, when none runs. Before, any project with a text title failed:
"The editable graphic could not be rendered: Start the desktop application before rendering editable graphics."

The real checks run in a new Python process (a test process often has a Qt application already, which would hide
the bug). Every folder is a temporary one; LOCALAPPDATA points into it, so the owner's data is never read."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

REPO = Path(__file__).resolve().parents[1]
HAS_FFMPEG = bool(shutil.which("ffmpeg"))

# Runs in its own process: argv = repo, work folder. Prints one JSON line: each step's result or its error.
DRIVER = r'''
import json, os, sys, threading
from pathlib import Path
repo, root = Path(sys.argv[1]), Path(sys.argv[2])
sys.path.insert(0, str(repo))
os.chdir(repo)
out = {}

def step(name, function):
    try:
        out[name] = {"ok": True, "value": function()}
    except Exception as error:
        out[name] = {"ok": False, "error": f"{type(error).__name__}: {error}"}

from PySide6.QtGui import QGuiApplication
import headless

def from_a_thread():
    made = []
    worker = threading.Thread(target=lambda: made.append(headless.ensure_qt()))
    worker.start()
    worker.join()
    return {"returned": made[0] is not None, "running": QGuiApplication.instance() is not None}
step("thread", from_a_thread)

def export():
    from content_policy import ContentPolicy
    class Calm:  # The content check's classifier: never the owner's model.
        def score(self, picture):
            return 0.01
    result = headless.run_job("export", {"project": str(root / "titled.cutroom"), "audit": False},
                              data_dir=root / "data", content_policy=ContentPolicy(root / "policy", classifier=Calm()))
    return {"file": result["files"][0]}
step("export", export)

def frame():
    import mcp_server
    server = mcp_server.Server(eyes=True, root=root, log_dir=None, data_dir=root / "data", policy_dir=root / "policy")
    answer = server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
        "name": "cutroom_frame", "arguments": {"project": str(root / "titled.cutroom"), "time_ms": 1000}}})
    if "error" in answer:
        raise RuntimeError(answer["error"]["message"])
    result = answer["result"]
    if result.get("isError"):
        raise RuntimeError(json.dumps(result)[:600])
    return {"images": [item.get("mimeType") for item in result["content"] if item.get("type") == "image"]}
step("frame", frame)

def application():
    import fonts
    app = QGuiApplication.instance()
    return {"platform": app.platformName(), "same": headless.ensure_qt() is app, "fonts": len(fonts._REGISTERED),
            "registered": sum(1 for ident in fonts._REGISTERED.values() if ident >= 0)}
step("application", application)
print("RESULT " + json.dumps(out))
'''


def make_titled_project(root: Path) -> Path:
    """A 2 s video with a text title over it, saved as root/titled.cutroom."""
    from effects import Graphic
    import media_engine as engine
    from project import Editor, Project
    from project_store import save_new_project
    ffmpeg, _ffprobe = engine.discover_tools()
    media = root / "clip.mp4"
    subprocess.run([ffmpeg, "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=2",
                    "-f", "lavfi", "-i", "sine=f=440:d=2:sample_rate=48000", "-c:v", "libx264", "-preset",
                    "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(media)],
                   check=True, capture_output=True, timeout=120,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    editor = Editor(Project.new("Titled"))
    editor.set_sequence_settings(width=640, height=360, fps=30)
    source = editor.add_source(engine.probe_media(media))
    editor.add_clip(source, "v1", start_ms=0, in_ms=0, duration_ms=2000)
    editor.add_graphic(Graphic(kind="text", text="Patience - صبر"), "v2", 0, 2000, name="Title")
    path = root / "titled.cutroom"
    save_new_project(editor.project, path)
    return path


@unittest.skipUnless(HAS_FFMPEG, "FFmpeg is needed")
class HeadlessTextTitleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temporary = tempfile.TemporaryDirectory(prefix="cutroom-headless-qt-", ignore_cleanup_errors=True)
        cls.addClassCleanup(temporary.cleanup)
        cls.root = Path(temporary.name)
        make_titled_project(cls.root)
        (cls.root / "driver.py").write_text(DRIVER, encoding="utf-8")
        (cls.root / "local").mkdir()
        environment = dict(os.environ, LOCALAPPDATA=str(cls.root / "local"), CUTROOM_WHISPER_MODEL="",
                           PYTHONIOENCODING="utf-8")
        environment.pop("QT_QPA_PLATFORM", None)  # ensure_qt itself chooses the offscreen platform.
        done = subprocess.run([sys.executable, "-I", "-B", str(cls.root / "driver.py"), str(REPO), str(cls.root)],
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600,
                              env=environment, cwd=str(REPO),
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        lines = [line for line in done.stdout.splitlines() if line.startswith("RESULT ")]
        cls.output = done.stdout[-2000:] + done.stderr[-2000:]
        cls.result = json.loads(lines[-1][len("RESULT "):]) if lines else {}

    def step(self, name):
        found = self.result.get(name)
        self.assertIsNotNone(found, f"The driver did not reach {name}: {self.output}")
        self.assertTrue(found["ok"], found.get("error"))
        return found["value"]

    def test_a_job_exports_a_project_with_a_text_title(self):
        import media_engine as engine
        written = Path(self.step("export")["file"])
        self.assertEqual(written.parent, self.root)
        facts = engine.probe_media(written)
        self.assertAlmostEqual(facts.duration_ms, 2000, delta=200)

    def test_cutroom_frame_draws_a_project_with_a_text_title(self):
        self.assertEqual(self.step("frame")["images"], ["image/png"])

    def test_the_application_is_offscreen_with_cutrooms_fonts_and_made_once(self):
        made = self.step("application")
        self.assertEqual(made["platform"], "offscreen")
        self.assertTrue(made["same"], "A second call reuses the application")
        self.assertGreater(made["registered"], 0, "Cutroom's own fonts are registered, as the app does")

    def test_another_thread_never_makes_the_application(self):
        self.assertEqual(self.step("thread"), {"returned": False, "running": False})


class ReuseTests(unittest.TestCase):
    def test_a_running_application_is_reused_and_left_as_it_is(self):
        from PySide6.QtGui import QFontDatabase
        from PySide6.QtWidgets import QApplication
        import headless
        app = QApplication.instance() or QApplication([])
        families = QFontDatabase.families()
        self.assertIs(headless.ensure_qt(), app)
        self.assertEqual(QFontDatabase.families(), families, "The desktop app's own fonts are not touched")


if __name__ == "__main__":
    unittest.main()
