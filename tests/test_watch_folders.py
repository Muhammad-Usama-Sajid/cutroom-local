"""Watch folders (order of work step 9, Continue Build Instructions section 2): files already in a folder are not
"new"; a new file is planned only after it stopped growing; each gets its own project and a queued plan (rules
without a model, a scripted model, or a recipe); nothing is applied or changed until review."""

import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from media_engine import discover_tools
from watch_folders import WatchError, WatchStore, plan_file

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _talk(path: Path) -> Path:
    ffmpeg, _probe = discover_tools()
    subprocess.run([ffmpeg, "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=25:d=5",
                    "-f", "lavfi", "-i", "sine=frequency=300:sample_rate=48000:duration=5", "-filter_complex",
                    "[1:a]volume='if(between(t,1.5,3.2),0,1)':eval=frame[a]", "-map", "0:v", "-map", "[a]",
                    "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-shortest", str(path)],
                   check=True, capture_output=True, timeout=120, creationflags=NO_WINDOW)
    return path


class ScriptedModel:
    id, model = "scripted", "t"

    def complete_json(self, system, prompt, schema, **_options):
        return {"summary": "a marker", "steps": [{"cmd": "marker.add", "args_json": json.dumps(
            {"position_ms": 500, "name": "Start"}), "reason": "r", "confidence": 0.8}]}


class WatchFolderTests(unittest.TestCase):
    def test_new_files_are_planned_after_they_stop_growing(self):
        with tempfile.TemporaryDirectory(prefix="cutroom-watch-") as folder:
            folder = Path(folder)
            inbox = folder / "inbox"
            inbox.mkdir()
            old = _talk(inbox / "old.mp4")
            store = WatchStore(folder / "data")
            watch = store.add(inbox, goal="clean_talk")
            with self.assertRaises(WatchError):
                store.add(inbox)
            self.assertEqual(store.new_files(), [], "Files that were there before are not new")
            new = _talk(inbox / "new talk.mp4")
            self.assertEqual(store.new_files(), [], "First look: it may still be growing")
            ready = store.new_files()
            self.assertEqual([path.name for _watch, path in ready], ["new talk.mp4"])
            item = plan_file(store, watch, new)  # No model: the rules find the pause.
            self.assertEqual(item["error"], "")
            self.assertEqual(item["plan"]["steps"][0]["cmd"], "timeline.extract_many")
            self.assertTrue(Path(item["project"]).is_file())
            self.assertEqual(store.new_files(), [], "Planned once")
            self.assertEqual([i["id"] for i in store.waiting()], [item["id"]])
            store.finish(item["id"], "dismissed")
            self.assertEqual(store.waiting(), [])
            self.assertTrue(old.is_file() and new.is_file(), "Watched files are never moved or removed")

    def test_a_model_or_a_recipe_plans_the_file(self):
        from recipes import RecipeStore
        with tempfile.TemporaryDirectory(prefix="cutroom-watch-") as folder:
            folder = Path(folder)
            inbox = folder / "inbox"
            inbox.mkdir()
            store = WatchStore(folder / "data")
            watch = store.add(inbox, goal="documentary")
            clip = _talk(inbox / "clip.mp4")
            item = plan_file(store, watch, clip, ScriptedModel())
            self.assertEqual(item["plan"]["steps"][0]["cmd"], "marker.add")
            recipes = RecipeStore(folder / "recipes")
            recipes.save("Mark start", "", [{"cmd": "marker.add", "args": {"position_ms": 100, "name": "Go"}}])
            second = store.add(folder, goal="", recipe="Mark start")
            other = _talk(folder / "other.mp4")
            item = plan_file(store, second, other, recipes=recipes)
            self.assertEqual((item["plan"]["provider"], item["plan"]["steps"][0]["error"]), ("recipe", ""))
            captions = dict(watch, goal="captions")
            failed = plan_file(store, captions, _talk(inbox / "third.mp4"))  # No model for a goal that needs one.
            self.assertIsNone(failed["plan"])
            self.assertIn("needs a model", failed["error"])

    def test_files_arriving_together_and_a_failed_file_planned_again(self):
        """Reviewer's finding 8: files that arrive together stay ready while the window plans one per look, and a
        file that could not be planned can be planned again (at its size now, with the model chosen now)."""
        import shutil
        with tempfile.TemporaryDirectory(prefix="cutroom-watch-") as folder:
            folder = Path(folder)
            inbox = folder / "inbox"
            inbox.mkdir()
            store = WatchStore(folder / "data")
            watch = store.add(inbox, goal="captions")  # A goal that needs a model.
            first = _talk(inbox / "first.mp4")
            second = Path(shutil.copy(first, inbox / "second.mp4"))
            self.assertEqual(store.new_files(), [], "First look: they may still be growing")
            self.assertEqual([path.name for _watch, path in store.new_files()], ["first.mp4", "second.mp4"])
            store.mark(first, "planned")  # The window plans one file per look...
            self.assertEqual([path.name for _watch, path in store.new_files()], ["second.mp4"],
                             "...and the other is still ready at the next look, not growing again")
            failed = plan_file(store, watch, second)  # No model: it fails.
            self.assertIsNone(failed["plan"])
            self.assertEqual(store.new_files(), [], "A failed file is not looked at again by itself")
            self.assertEqual(store.plan_again(failed["id"])["id"], failed["id"])
            self.assertEqual(store.waiting(), [], "Off the waiting list")
            self.assertEqual([path.name for _watch, path in store.new_files()], ["second.mp4"],
                             "Ready at the very next look, without waiting for it to stop growing")
            again = plan_file(store, watch, second, ScriptedModel())
            self.assertEqual(again["plan"]["steps"][0]["cmd"], "marker.add")
            self.assertEqual([item["id"] for item in store.waiting()], [again["id"]])
            self.assertIsNone(store.plan_again("no-such-item"))

    def test_the_review_queue_offers_plan_again_for_a_failed_file(self):
        from PySide6.QtWidgets import QApplication
        import watch_ui
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory(prefix="cutroom-watch-") as folder:
            folder = Path(folder)
            inbox = folder / "inbox"
            inbox.mkdir()
            store = WatchStore(folder / "data")
            watch = store.add(inbox, goal="captions")
            late = inbox / "late.mp4"
            late.write_bytes(b"not really a video")
            planned = store.enqueue(watch, inbox / "fine.mp4", folder / "fine.cutroom", {"steps": []})
            store.enqueue(watch, late, folder / "late.cutroom", None, "This goal needs a model.")
            store.mark(late, "failed")
            dialog = watch_ui.ReviewQueueDialog(store)
            try:
                self.assertEqual(dialog.list.count(), 2)
                self.assertFalse(dialog.again_button.isEnabled(), "A planned item: nothing to plan again")
                dialog.list.setCurrentRow(1)
                self.assertTrue(dialog.again_button.isEnabled(), "A failed item")
                dialog.again_button.click()
                self.assertEqual([item["id"] for item in store.waiting()], [planned["id"]])
                self.assertIn("late.mp4 will be planned again", dialog.status.text())
                self.assertEqual([path.name for _watch, path in store.new_files()], ["late.mp4"])
            finally:
                dialog.deleteLater()
                app.processEvents()


if __name__ == "__main__":
    unittest.main()
