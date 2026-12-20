"""tools/proof_run.py (PLAN_FINISHED_PRODUCT.md stage 1): the scorecard's numbers from a saved edit, and a run's data
folder that copies (never links) the owner's models and never writes to his data. Generated files only."""

import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock
import uuid

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from project import Editor, Project, Source
from project_store import save_new_project
from tools import proof_run


def edit_with(path: Path) -> Path:
    """A 20 s talk cut in two, one caption, one title graphic at 6 s and one B-roll photo at 15 s."""
    editor = Editor(Project.new("Proof"))
    editor.set_sequence_settings(width=1080, height=1920, fps=30)
    talk = editor.add_source(Source(uuid.uuid4().hex, "talk.mp4", "talk.mp4", "Video", 60000, True, True, 1080, 1920,
                                    30.0))
    editor.add_clip(talk, "v1", start_ms=0, in_ms=0, duration_ms=10000)
    editor.add_clip(talk, "v1", start_ms=10000, in_ms=12000, duration_ms=10000)
    photo = editor.add_source(Source(uuid.uuid4().hex, "photo.jpg", "photo.jpg", "Image", 5000, True, False, 1080,
                                     1920, 0.0))
    editor.add_clip(photo, "v2", start_ms=15000, in_ms=0, duration_ms=2000)
    import command_catalog
    import command_layer
    from project import Graphic
    command_catalog.install_commands()
    editor.add_graphic(Graphic(text="Title"), "v2", start_ms=6000, duration_ms=2000)
    command_layer.run(editor, "captions.add", {"at_ms": 1000, "text": "Hello", "duration_ms": 2000})
    save_new_project(editor.project, path)
    return path


class ScorecardTests(unittest.TestCase):
    def test_the_numbers_of_a_saved_edit(self):
        with tempfile.TemporaryDirectory() as folder:
            numbers = proof_run.project_numbers(edit_with(Path(folder) / "edit.cutroom"))
        self.assertEqual((numbers["captions"], numbers["graphics"], numbers["broll"], numbers["cuts"]), (1, 1, 1, 1))
        # Changes at 0, 6, 10, 15 and the end at 20 s: stretches of 6, 4, 5 and 5 s - three over 4 s.
        self.assertEqual((numbers["longest_still_s"], numbers["still_over_limit"]), (6.0, 3))

    def test_the_scorecard_lists_each_video_with_a_column_for_his_mark(self):
        with tempfile.TemporaryDirectory() as folder:
            run = Path(folder)
            project = edit_with(run / "edit.cutroom")
            store = mock.Mock(items=[
                {"file": "C:/v/IMG_1.MOV", "words": "", "status": "done", "started": "2026-12-01 10:00:00",
                 "ended": "2026-12-01 10:09:30", "project": str(project), "mp4": "",
                 "checks": {"seconds": 20.0, "lufs": -14.0, "black_frames": []}, "used": ["Not done: a cut"]},
                {"file": "C:/v/IMG_2.MOV", "words": "no music", "status": "failed", "error": "the export failed"}])
            rows = proof_run.scorecard(run, store)
            text = (run / "SCORECARD.md").read_text(encoding="utf-8")
            saved = json.loads((run / "scorecard.json").read_text(encoding="utf-8"))
        self.assertEqual(rows[0]["minutes"], 9.5)
        self.assertEqual(rows[0]["words"], "(none: standing order)")
        self.assertEqual(rows[0]["left_out"], 1)
        self.assertIn("| Owner's mark |", text)
        self.assertIn("| IMG_1.MOV | edited | 9.5 | 20.0 | 1 | 1 |", text)
        self.assertIn("FAILED: the export failed", text)
        self.assertEqual(len(saved), 2)


class DataFolderTests(unittest.TestCase):
    def test_the_owners_models_are_copied_and_his_folder_is_only_read(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            owner = root / "owner"
            (owner / "models" / "mediapipe").mkdir(parents=True)
            (owner / "models" / "mediapipe" / "m.tflite").write_bytes(b"model")
            (owner / "vidu").mkdir()
            (owner / "vidu" / "rules.json").write_text("{}", encoding="utf-8")
            (owner / "ai").mkdir()
            (owner / "ai" / "consent.json").write_text('{"claude_cli": "2026-11-17"}', encoding="utf-8")
            (owner / "ai" / "keys.json").write_text("{}", encoding="utf-8")
            (owner / "engines.json").write_text('{"folders": ["D:/engines"]}', encoding="utf-8")
            before = sorted(str(path) for path in owner.rglob("*"))
            with mock.patch.object(proof_run, "OWNER_DATA", owner), \
                    mock.patch.object(proof_run, "PROOF_HOME", root / "proof"):
                data = proof_run.prepare_data(root / "proof" / "runs" / "r1")
            copied = data / "models" / "mediapipe" / "m.tflite"
            self.assertEqual(copied.read_bytes(), b"model")
            self.assertFalse(copied.is_symlink() or os.path.islink(data / "models"), "a copy, never a link")
            self.assertTrue((data / "vidu" / "rules.json").is_file(), "his rules (caption speed) come with the run")
            self.assertTrue((data / "ai" / "consent.json").is_file(), "his consent for Claude: no question asked")
            self.assertFalse((data / "ai" / "keys.json").exists(), "his keys never")
            self.assertTrue((data / "engines.json").is_file(), "where the animation engines live")
            self.assertEqual(sorted(str(path) for path in owner.rglob("*")), before, "nothing written to his data")

    def test_only_his_stock_keys_are_copied_never_another_key(self):
        """The second proof run (2 Dec 2026) had no stock key in its data folder: 2-3 photos a video, "no B-rolls".
        The run now copies the Pexels / Pixabay entries of his Asset Hub secrets - and nothing else."""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            owner = root / "owner"
            secrets = owner / "extensions-data" / "asset-hub" / "secrets.json"
            secrets.parent.mkdir(parents=True)
            secrets.write_text(json.dumps({"pixabay": "UElYQUJBWQ==", "pexels": "UEVYRUxT", "unsplash": "VU5T",
                                           "openai": "T1BFTkFJ", "freesound": "RlJFRQ=="}), encoding="utf-8")
            (owner / "models" / "opencv").mkdir(parents=True)
            (owner / "models" / "opencv" / "m.onnx").write_bytes(b"model")
            before = {str(path): path.read_bytes() for path in owner.rglob("*") if path.is_file()}
            with mock.patch.object(proof_run, "OWNER_DATA", owner), \
                    mock.patch.object(proof_run, "PROOF_HOME", root / "proof"):
                data = proof_run.prepare_data(root / "proof" / "runs" / "r1")
            copied = json.loads((data / "extensions-data" / "asset-hub" / "secrets.json").read_text(encoding="utf-8"))
            self.assertEqual(copied, {"pixabay": "UElYQUJBWQ==", "pexels": "UEVYRUxT"}, "the stock keys only")
            self.assertEqual({str(path): path.read_bytes() for path in owner.rglob("*") if path.is_file()}, before,
                             "nothing written to his data")
            secrets.unlink()
            with mock.patch.object(proof_run, "OWNER_DATA", owner), \
                    mock.patch.object(proof_run, "PROOF_HOME", root / "proof"):
                data = proof_run.prepare_data(root / "proof" / "runs" / "r2")
            self.assertFalse((data / "extensions-data").exists(), "no file: nothing copied")
            log = (root / "proof" / "runs" / "r2" / "run.log").read_text(encoding="utf-8")
            self.assertIn("no stock keys copied", log)


if __name__ == "__main__":
    unittest.main()
