"""A rename a virus scanner holds for a moment is tried again (file_moves.replace; 17 Nov 2026: installing a skill or
an extension failed with "Access is denied" now and then after Defender was set to a stricter check)."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import file_moves


class ReplaceTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom-moves-")
        self.addCleanup(self.temporary.cleanup)
        self.folder = Path(self.temporary.name)

    def test_a_brief_hold_is_waited_out(self):
        source, target = self.folder / "new", self.folder / "final"
        source.mkdir()
        real = os.replace
        refusals = [PermissionError(5, "Access is denied")] * 2

        def held(a, b):
            if refusals:
                raise refusals.pop()
            return real(a, b)
        with mock.patch.object(file_moves.os, "replace", side_effect=held) as replace, \
                mock.patch.object(file_moves.time, "sleep") as slept:
            file_moves.replace(source, target)
        self.assertTrue(target.is_dir())
        self.assertEqual(replace.call_count, 3)
        self.assertEqual(slept.call_count, 2)

    def test_a_lasting_refusal_and_any_other_error_are_raised(self):
        with mock.patch.object(file_moves.os, "replace", side_effect=PermissionError(5, "denied")) as replace, \
                mock.patch.object(file_moves.time, "sleep"):
            with self.assertRaises(PermissionError):
                file_moves.replace("a", "b")
        self.assertEqual(replace.call_count, len(file_moves.WAITS_S) + 1)
        with mock.patch.object(file_moves.os, "replace", side_effect=FileNotFoundError("gone")) as replace:
            with self.assertRaises(FileNotFoundError):
                file_moves.replace("a", "b")
        self.assertEqual(replace.call_count, 1, "only a refusal is tried again")

    def test_installing_a_skill_waits_out_a_held_folder(self):
        import skills
        from command_fixtures import fixture_skill_store
        store = fixture_skill_store()
        real = os.replace
        refusals = [PermissionError(5, "Access is denied")]

        def held(a, b):
            if refusals and Path(b).parent.name == "skills":
                raise refusals.pop()
            return real(a, b)
        source = self.folder / "source" / "held-skill"
        manifest = {"id": "held-skill", "name": "Held skill (test)", "description": "A skill whose folder is held.",
                    "goals": ["polish"], "languages": [], "version": "1.0", "cutroom_versions": ">=0.1",
                    "requires": [], "use_when": "A test needs a skill.", "author": "Cutroom tests"}
        skills.write_skill(source, manifest, "## When to use\nA test.\n\n## Instructions\nNothing to do.\n\n## Do\n"
                                             "- Nothing.\n\n## Don't\n- Nothing.")
        with mock.patch.object(file_moves.os, "replace", side_effect=held), \
                mock.patch.object(file_moves.time, "sleep"):
            store.install(source)
        self.assertEqual(refusals, [], "the folder was held once")
        self.assertIn("held-skill", [skill.id for skill in store.list()])


if __name__ == "__main__":
    unittest.main()
