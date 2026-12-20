"""Headless runner and command line (owner's command layer, sections 1.5-1.7): a plan of commands applied to a
project file without the interface, validated, saved to a new file; the catalog for AI models; project validation;
the read-only summary and probe. Every run here uses a temporary data folder, never the owner's."""

import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
import unittest.mock
import wave

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import command_catalog
import cutroom_cli
from command_fixtures import basic
import headless
from project import Editor
from project_store import load_project, save_new_project

command_catalog.install_commands()


class HeadlessCliTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom-cli-", ignore_cleanup_errors=True)
        self.root = Path(self.temporary.name)
        # The command line configures the editor from the app's data folder: here a temporary one (these tests read
        # and wrote %LOCALAPPDATA%\Cutroom Local before item 88), put back afterwards.
        self.app_data = self.root / "appdata"
        self.saved = headless.snapshot()
        patcher = unittest.mock.patch("self_test.default_data_dir", return_value=self.app_data)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(headless.restore, self.saved)
        editor, self.refs = basic()
        editor.set_source_protected_ranges(self.refs["talk"], [[1000, 3000]])
        self.project = self.root / "talk.cutroom"
        save_new_project(editor.project, self.project)
        self.original = self.project.read_bytes()

    def tearDown(self):
        self.temporary.cleanup()

    def cli(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = cutroom_cli.main([str(a) for a in argv])
        text = out.getvalue()
        return code, (json.loads(text) if text.strip().startswith("{") else text)

    def plan(self, steps, name="plan.json"):
        path = self.root / name
        path.write_text(json.dumps(steps), encoding="utf-8")
        return path

    def test_a_plan_runs_without_the_interface_and_saves_a_new_file(self):
        plan = self.plan([{"cmd": "clip.split", "args": {"clip_id": self.refs["v1b"], "position_ms": 15000},
                           "reason": "a pause", "confidence": 0.9},
                          {"cmd": "marker.add", "args": {"position_ms": 3000, "name": "From the CLI"}}])
        code, report = self.cli("run", self.project, plan)
        self.assertEqual(code, 0, report)
        self.assertTrue(report["ok"])
        self.assertEqual([s["ok"] for s in report["steps"]], [True, True])
        self.assertTrue(any(line.startswith("Added clip") for line in report["changes"]))
        saved = Path(report["saved_to"])
        self.assertEqual(saved.name, "talk.edited.cutroom")
        edited = load_project(saved)
        self.assertEqual(len([c for c in edited.clips if c.track_id == "v1"]), 3)
        self.assertIn("From the CLI", [m.name for m in edited.markers])
        self.assertEqual(self.project.read_bytes(), self.original, "The original file is never changed")

    def test_dry_run_reports_without_saving(self):
        plan = self.plan([{"cmd": "marker.add", "args": {"position_ms": 2500, "name": "Preview"}}])
        code, report = self.cli("run", self.project, plan, "--dry-run")
        self.assertEqual(code, 0)
        self.assertIsNone(report["saved_to"])
        self.assertEqual(report["changes"], ["Added marker 'Preview'."])
        self.assertFalse((self.root / "talk.edited.cutroom").exists())

    def test_a_bad_step_stops_the_plan_and_saves_nothing(self):
        plan = self.plan([{"cmd": "marker.add", "args": {"position_ms": 2500, "name": "Fine"}},
                          {"cmd": "clip.split", "args": {"clip_id": self.refs["v1a"], "position_ms": "later"}},
                          {"cmd": "marker.add", "args": {"position_ms": 2600, "name": "Never run"}}])
        code, report = self.cli("run", self.project, plan)
        self.assertEqual(code, 1)
        self.assertEqual([s["ok"] for s in report["steps"]], [True, False])
        self.assertIn("whole number", report["steps"][1]["error"])
        self.assertIsNone(report["saved_to"])
        self.assertEqual(self.project.read_bytes(), self.original)

    def test_an_automatic_plan_may_not_cut_a_protected_range(self):
        plan = self.plan([{"cmd": "timeline.extract", "args": {"start_ms": 1500, "end_ms": 2500}}])
        code, report = self.cli("run", self.project, plan)
        self.assertEqual(code, 1)
        self.assertTrue(any(v.startswith("protected-range") for v in report["violations"]), report["violations"])
        self.assertIsNone(report["saved_to"])

    def test_the_result_never_overwrites_the_project_or_an_existing_file(self):
        """run_plan saved over the project when --out named it and over any existing target; now the project is
        never written, an existing file only with overwrite=True (the command line's explicit --out)."""
        from headless import run_plan
        steps = [{"cmd": "marker.add", "args": {"position_ms": 2500, "name": "New"}}]
        with self.assertRaisesRegex(FileExistsError, "never over the project itself"):
            run_plan(self.project, steps, out_path=self.project, overwrite=True)
        other = self.root / "other.cutroom"
        other.write_bytes(self.original)
        with self.assertRaisesRegex(FileExistsError, "exists already"):
            run_plan(self.project, steps, out_path=other)
        self.assertEqual(other.read_bytes(), self.original)
        default = self.root / "talk.edited.cutroom"
        default.write_bytes(self.original)
        with self.assertRaisesRegex(FileExistsError, "exists already"):
            run_plan(self.project, steps)
        self.assertEqual(default.read_bytes(), self.original)
        report = run_plan(self.project, steps, out_path=other, overwrite=True)
        self.assertEqual(report["saved_to"], str(other))
        self.assertIn("New", [marker.name for marker in load_project(other).markers])
        self.assertEqual(self.project.read_bytes(), self.original)
        code, report = self.cli("run", self.project, self.plan(steps), "--out", self.project)
        self.assertEqual(code, 2)
        self.assertIn("never over the project itself", report["error"])
        self.assertEqual(self.project.read_bytes(), self.original)

    def test_the_catalog_and_validation(self):
        out = self.root / "catalog.json"
        code, text = self.cli("catalog", "--format", "json", "--out", out)
        self.assertEqual(code, 0)
        data = json.loads(out.read_text(encoding="utf-8"))
        ids = {command["id"] for command in data["commands"]}
        self.assertTrue({"clip.split", "timeline.extract_many", "captions.restyle"} <= ids)
        self.assertTrue(all(command["use_when"] and command["example"] for command in data["commands"]))
        code, report = self.cli("validate", self.project)
        self.assertEqual((code, report["ok"]), (0, True))


    def test_summary_and_probe_are_read_only(self):
        code, summary = self.cli("summary", self.project)
        self.assertEqual(code, 0, summary)
        self.assertTrue(summary["valid"])
        self.assertIn(self.refs["v1b"], summary["brief"])
        talk = next(source for source in summary["sources"] if source["id"] == self.refs["talk"])
        self.assertEqual(talk["protected_ranges"], [[1000, 3000]])
        self.assertEqual(self.project.read_bytes(), self.original)
        sound = self.root / "tone.wav"
        with wave.open(str(sound), "wb") as stream:
            stream.setnchannels(1)
            stream.setsampwidth(2)
            stream.setframerate(8000)
            stream.writeframes(b"\x00\x00" * 4000)
        code, facts = self.cli("probe", sound)
        self.assertEqual((code, facts["type"], facts["audio"]), (0, "Audio", True))
        self.assertAlmostEqual(facts["duration_ms"], 500, delta=50)
        code, report = self.cli("summary", self.root / "none.cutroom")
        self.assertEqual((code, report["ok"]), (2, False))
        self.assertFalse(self.app_data.exists(), "summary and probe need no data folder")

    def test_the_summary_shows_each_pictures_colour_choice(self):
        """C20 (colour_management): the summary says which colour space a picture is read in, and whether the owner
        chose it in the Media Bin or it was found in the file; sound has none."""
        editor, refs = basic()
        editor.set_source_color_input([refs["talk"]], "slog3")
        path = self.root / "coloured.cutroom"
        save_new_project(editor.project, path)
        summary = headless.project_summary(path)
        sources = {source["id"]: source for source in summary["sources"]}
        talk = sources[refs["talk"]]["colour"]
        self.assertEqual((talk["space"], talk["chosen"]), ("slog3", True))
        self.assertIn("Sony S-Log3", talk["text"])
        self.assertIn("chosen by you", talk["text"])
        photo = sources[refs["photo"]]["colour"]
        self.assertEqual(photo["chosen"], False)
        self.assertIn("found in the file", photo["text"])
        self.assertNotIn("colour", sources[refs["music"]], "Sound has no colour space")

    def test_a_run_uses_the_data_folder_it_was_given_and_restore_puts_the_editor_back(self):
        """configure() (shared by the command line and the MCP server) sets the content gate, the template library
        and Vidu's data on the Editor class; restore() takes them away again."""
        before = (Editor.content_gate, Editor.template_store, Editor.vidu_default)
        code, report = self.cli("run", self.project, self.plan([{"cmd": "template.list", "args": {}}]), "--dry-run")
        self.assertEqual(code, 0, report)
        self.assertTrue(report["steps"][0]["result"], "the seeded examples of the temporary library")
        self.assertEqual(Path(Editor.template_store.root), self.app_data / "templates")
        self.assertIsNotNone(Editor.content_gate)
        self.assertIsNotNone(Editor.vidu_default)
        headless.restore(self.saved)
        self.assertEqual((Editor.content_gate, Editor.template_store, Editor.vidu_default), before)


if __name__ == "__main__":
    unittest.main()
