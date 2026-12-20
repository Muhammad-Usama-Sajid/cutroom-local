"""The edit-path speedups must be exactly equivalent to what they replaced.

project.plain_data() replaces dataclasses.asdict() in Project.to_dict(), and a
compiled regex replaces the per-character identifier check. Saved files,
change detection and dirty state depend on both, so equality is checked on a
rich project (graphics, keyframes, groups, a nested composition, markers,
protection) and over a wide character range.
"""

from dataclasses import asdict
import json
import unittest

from effects import Graphic
from project import Editor, Project, Source, _identifier, plain_data


def _old_identifier_ok(value):
    return bool(isinstance(value, str) and value and "\0" not in value and len(value) <= 128
                and all(char.isascii() and (char.isalnum() or char in "_-") for char in value))


def _new_identifier_ok(value):
    try:
        _identifier(value, "x")
        return True
    except ValueError:
        return False


class ProjectFastPathTests(unittest.TestCase):
    def rich_project(self):
        editor = Editor()
        video = next(t.id for t in editor.project.tracks if t.kind == "Video")
        source = Source(id="src-1", path="C:/media/a b ü.mp4", name="A ü", media_type="Video",
                        duration_ms=60_000, has_video=True, has_audio=True, width=1920, height=1080,
                        fps=29.97)
        editor.add_source(source)
        editor.set_source_protected_ranges("src-1", [(1000, 2000)])
        first = editor.add_clip("src-1", video, 0, 1000, 3000)
        second = editor.add_clip("src-1", video, 3000, 5000, 2000)
        effect = editor.add_effect(first, "transform")
        editor.set_keyframe(first, effect, "x", 0, 0.0, "linear")
        editor.set_keyframe(first, effect, "x", 1500, 120.5, "hold")
        editor.add_effect(second, "color")
        upper = editor.add_track("Video")
        upper = editor.project.tracks[-1].id if not isinstance(upper, str) else upper
        title = editor.add_graphic(Graphic(kind="text", text="سلام Hello اردو"), upper, 0, 2000, "Title")
        editor.add_marker(1200, "Beat ✓")
        editor.create_layer_group("Group", [first, title])
        editor.nest_layers("Comp", [second])
        return editor.project

    def test_to_dict_matches_dataclasses_asdict_exactly(self):
        project = self.rich_project()
        self.assertEqual(plain_data(project), asdict(project))
        self.assertTrue(any(s.is_composition for s in project.sources))
        self.assertTrue(any(c.is_group for c in project.clips))
        # Same serialized bytes as the previous implementation.
        expected = {"format": project.to_dict()["format"], "schema_version": project.to_dict()["schema_version"],
                    "timebase": "milliseconds", **asdict(project)}
        self.assertEqual(json.dumps(project.to_dict(), sort_keys=True), json.dumps(expected, sort_keys=True))
        roundtrip = Project.from_dict(json.loads(json.dumps(project.to_dict())))
        self.assertEqual(plain_data(roundtrip), asdict(roundtrip))

    def test_plain_data_does_not_alias_mutable_values(self):
        project = self.rich_project()
        data = plain_data(project)
        data["clips"][0]["effects"][0]["params"]["x"] = 999
        self.assertNotEqual(project.clips[0].effects[0].params.get("x"), 999)

    def test_clone_matches_deepcopy_and_shares_no_mutable_state(self):
        from copy import deepcopy
        from project import clone_data
        project = self.rich_project()
        clone = clone_data(project)
        self.assertEqual(asdict(clone), asdict(deepcopy(project)))
        self.assertIs(type(clone), type(project))

        def mutable_ids(value, seen):
            if isinstance(value, (str, int, float, bool, type(None))):
                return
            seen.add(id(value))
            if isinstance(value, dict):
                for item in value.values():
                    mutable_ids(item, seen)
            elif isinstance(value, (list, tuple)):
                for item in value:
                    mutable_ids(item, seen)
            elif hasattr(value, "__dict__"):
                for item in vars(value).values():
                    mutable_ids(item, seen)
        original, copied = set(), set()
        mutable_ids(project, original)
        mutable_ids(clone, copied)
        self.assertFalse(original & copied, "A clone must not alias any mutable object")
        # Editing through the editor still leaves undo history independent.
        editor = Editor(project)
        before = asdict(editor.project)
        editor.add_marker(2500, "After")
        self.assertNotEqual(asdict(editor.project), before)
        editor.undo()
        self.assertEqual(asdict(editor.project), before)

    def test_identifier_check_matches_previous_predicate(self):
        samples = ["a", "A-9_z", "", "a\0", "x" * 128, "x" * 129, "a b", "a.b", "é", "١٢", "a\n", "_-_"]
        samples += [chr(code) for code in range(0, 0x3000)]
        samples += ["id" + chr(code) for code in (0x0660, 0x00B2, 0x2160, 0xFF21, 0x212A)]
        for value in samples:
            self.assertEqual(_new_identifier_ok(value), _old_identifier_ok(value), repr(value))


if __name__ == "__main__":
    unittest.main()
