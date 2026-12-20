"""Core timeline, project safety, and recovery acceptance checks."""

from copy import deepcopy
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from project import Clip, Editor, Project, Source, new_id
from project_store import RecoveryStore, load_project, save_project


class ProjectTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom_project_")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.editor = Editor()

    def source(self, name="clip.mp4", duration=10_000, media_type="Video"):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"unchanged source fixture")
        source = Source(
            id=new_id(), path=str(path), name=path.name, media_type=media_type,
            duration_ms=duration, has_video=media_type != "Audio",
            has_audio=media_type != "Image", width=320 if media_type != "Audio" else 0,
            height=180 if media_type != "Audio" else 0, fps=30.0 if media_type == "Video" else 0.0,
        )
        return self.editor.add_source(source)

    def test_source_paths_deduplicate_but_same_names_in_other_folders_remain(self):
        first = self.source("first/clip.mp4")
        second = self.source("second/clip.mp4")
        source = deepcopy(self.editor.project.source(first))
        source.id = new_id()
        source.path = str(self.root / "first" / ".." / "first" / "clip.mp4")
        self.assertEqual(self.editor.add_source(source), first)
        if os.name == "nt":
            source.path = source.path.upper()
            self.assertEqual(self.editor.add_source(source), first)
        self.assertNotEqual(first, second)
        self.assertEqual(len(self.editor.project.sources), 2)

    def test_default_append_and_split_preserve_source_time_and_linked_sound(self):
        source_id = self.source()
        first = self.editor.add_clip(source_id, "v1", in_ms=1000, duration_ms=5000)
        second = self.editor.add_clip(source_id, "v1", duration_ms=2000)
        right = self.editor.split_clip(first, 2000)
        self.assertEqual((self.editor.project.clip(first).in_ms, self.editor.project.clip(first).duration_ms), (1000, 2000))
        self.assertEqual((self.editor.project.clip(right).start_ms, self.editor.project.clip(right).in_ms, self.editor.project.clip(right).duration_ms), (2000, 3000, 3000))
        self.assertEqual(self.editor.project.clip(second).start_ms, 5000)
        self.assertEqual(self.editor.project.duration_ms, 7000)
        self.editor.undo()
        self.assertEqual(len(self.editor.project.clips), 2)
        self.assertEqual(self.editor.project.clip(first).duration_ms, 5000)
        self.editor.redo()
        self.assertEqual(self.editor.project.clip(right).in_ms, 3000)

    def test_invalid_split_bounds_are_atomic(self):
        clip = self.editor.add_clip(self.source(), "v1")
        before = self.editor.project.to_dict()
        revision = self.editor.revision
        for point in (0, 10_000, -1, 10_001):
            with self.assertRaises(ValueError):
                self.editor.split_clip(clip, point)
            self.assertEqual(self.editor.project.to_dict(), before)
            self.assertEqual(self.editor.revision, revision)

    def test_trim_has_anchored_inspector_and_standard_left_edge_modes(self):
        clip = self.editor.add_clip(self.source(), "v1", start_ms=1000, duration_ms=7000)
        self.editor.trim_clip(clip, 2000, 6000)
        trimmed = self.editor.project.clip(clip)
        self.assertEqual((trimmed.start_ms, trimmed.in_ms, trimmed.end_ms), (1000, 2000, 5000))
        self.editor.undo()
        self.editor.trim_clip(clip, 2000, 7000, keep_end=True)
        trimmed = self.editor.project.clip(clip)
        self.assertEqual((trimmed.start_ms, trimmed.in_ms, trimmed.end_ms), (3000, 2000, 8000))

    def test_extension_into_another_clip_is_rejected_without_history_change(self):
        source_id = self.source()
        first = self.editor.add_clip(source_id, "v1", duration_ms=3000)
        self.editor.add_clip(source_id, "v1", duration_ms=3000)
        before = self.editor.project.to_dict()
        revision = self.editor.revision
        with self.assertRaises(ValueError):
            self.editor.trim_clip(first, 0, 4000)
        self.assertEqual(self.editor.project.to_dict(), before)
        self.assertEqual(self.editor.revision, revision)

    def test_move_track_compatibility_and_snapping(self):
        source_id = self.source()
        first = self.editor.add_clip(source_id, "v1", duration_ms=3000)
        second = self.editor.add_clip(source_id, "v2", start_ms=5000, duration_ms=2000)
        self.editor.move_clip(second, 3040, "v1", snap_ms=100)
        self.assertEqual(self.editor.project.clip(second).start_ms, 3000)
        self.assertEqual(self.editor.project.clip(second).track_id, "v1")
        self.editor.move_clip(first, 0, "a1")
        self.assertEqual(self.editor.project.clip(first).track_id, "a1")
        image = self.editor.add_clip(self.source("still.png", media_type="Image"), "v2")
        before = self.editor.project.to_dict()
        with self.assertRaises(ValueError):
            self.editor.move_clip(image, 0, "a2")
        self.assertEqual(self.editor.project.to_dict(), before)

    def test_reorder_swaps_adjacent_clips_and_retains_gap(self):
        first = self.editor.add_clip(self.source("first.mp4"), "v1", start_ms=1000, duration_ms=2000)
        second = self.editor.add_clip(self.source("second.mp4"), "v1", start_ms=4000, duration_ms=3000)
        self.editor.reorder_clip(second, -1)
        self.assertEqual((self.editor.project.clip(second).start_ms, self.editor.project.clip(first).start_ms), (1000, 5000))
        self.assertEqual(self.editor.project.duration_ms, 7000)
        self.editor.undo()
        self.assertEqual(self.editor.project.clip(first).start_ms, 1000)
        self.assertEqual(self.editor.project.clip(second).start_ms, 4000)

    def test_delete_leaves_other_clips_unchanged(self):
        source_id = self.source()
        first = self.editor.add_clip(source_id, "v1", duration_ms=2000)
        second = self.editor.add_clip(source_id, "v1", duration_ms=2000)
        self.editor.remove_clip(first)
        self.assertEqual(self.editor.project.clip(second).start_ms, 2000)
        self.editor.undo()
        self.assertEqual(len(self.editor.project.clips), 2)

    def test_ripple_splits_spanning_audio_and_preserves_exact_mapping(self):
        source_id = self.source(duration=20_000)
        selected = self.editor.add_clip(source_id, "v1", start_ms=2000, in_ms=3000, duration_ms=3000)
        after = self.editor.add_clip(source_id, "v1", start_ms=5000, in_ms=8000, duration_ms=2000)
        spanning = self.editor.add_clip(source_id, "a1", start_ms=0, in_ms=1000, duration_ms=10_000)
        before = self.editor.project.to_dict()
        self.editor.remove_clip(selected, ripple=True)
        self.assertEqual(self.editor.project.clip(after).start_ms, 2000)
        audio = sorted((clip for clip in self.editor.project.clips if clip.track_id == "a1"), key=lambda clip: clip.start_ms)
        self.assertEqual([(clip.start_ms, clip.in_ms, clip.duration_ms) for clip in audio], [(0, 1000, 2000), (2000, 6000, 5000)])
        self.assertEqual(audio[0].id, spanning)
        self.assertNotEqual(audio[0].id, audio[1].id)
        self.editor.undo()
        self.assertEqual(self.editor.project.to_dict(), before)

    def test_ripple_trims_partial_overlaps_and_drops_covered_clips(self):
        source_id = self.source(duration=20_000)
        selected = self.editor.add_clip(source_id, "v1", start_ms=2000, duration_ms=3000)
        left = self.editor.add_clip(source_id, "v2", start_ms=1000, in_ms=1000, duration_ms=3000)
        right = self.editor.add_clip(source_id, "a1", start_ms=4000, in_ms=6000, duration_ms=3000)
        covered = self.editor.add_clip(source_id, "a2", start_ms=3000, duration_ms=1000)
        self.editor.remove_clip(selected, ripple=True)
        self.assertEqual((self.editor.project.clip(left).start_ms, self.editor.project.clip(left).duration_ms), (1000, 1000))
        self.assertEqual((self.editor.project.clip(right).start_ms, self.editor.project.clip(right).in_ms, self.editor.project.clip(right).duration_ms), (2000, 7000, 2000))
        self.assertNotIn(covered, [clip.id for clip in self.editor.project.clips])

    def test_locks_block_direct_edits_and_cross_track_ripple_atomically(self):
        source_id = self.source()
        selected = self.editor.add_clip(source_id, "v1", duration_ms=2000)
        self.editor.add_clip(source_id, "a1", start_ms=3000, duration_ms=2000)
        self.editor.set_track_state("a1", locked=True)
        before = self.editor.project.to_dict()
        with self.assertRaises(ValueError):
            self.editor.remove_clip(selected, ripple=True)
        self.assertEqual(self.editor.project.to_dict(), before)
        self.editor.set_track_state("v1", locked=True)
        for action in (
            lambda: self.editor.split_clip(selected, 1000),
            lambda: self.editor.move_clip(selected, 5000),
            lambda: self.editor.trim_clip(selected, 0, 1000),
            lambda: self.editor.remove_clip(selected),
            lambda: self.editor.add_clip(source_id, "v1"),
        ):
            with self.assertRaises(ValueError):
                action()
        self.editor.set_track_state("v1", locked=False)
        self.editor.remove_clip(selected)

    def test_dirty_tracks_last_manual_save_through_undo_and_redo(self):
        self.assertFalse(self.editor.dirty)
        source_id = self.source()
        self.editor.mark_saved()
        self.assertFalse(self.editor.dirty)
        self.editor.add_clip(source_id, "v1", duration_ms=2000)
        self.assertTrue(self.editor.dirty)
        self.editor.undo()
        self.assertFalse(self.editor.dirty)
        self.editor.redo()
        self.assertTrue(self.editor.dirty)
        self.editor.reset(self.editor.project, saved=False)
        self.assertTrue(self.editor.dirty)
        self.assertFalse(self.editor.can_undo)

    def test_sequence_settings_undo_and_validation(self):
        self.editor.set_sequence_settings(width=1080, height=1920, fps=25, name="Portrait")
        self.assertEqual((self.editor.project.width, self.editor.project.height, self.editor.project.fps, self.editor.project.name), (1080, 1920, 25, "Portrait"))
        self.editor.undo()
        self.assertEqual(self.editor.project.width, 1920)
        before = self.editor.project.to_dict()
        with self.assertRaises(ValueError):
            self.editor.set_sequence_settings(width=1079, height=1920, fps=25)
        self.assertEqual(self.editor.project.to_dict(), before)

    def test_images_default_five_seconds_and_support_longer_holds(self):
        source_id = self.source("still.png", duration=5000, media_type="Image")
        clip = self.editor.add_clip(source_id, "v1")
        self.assertEqual(self.editor.project.clip(clip).duration_ms, 5000)
        self.editor.trim_clip(clip, 0, 15_000)
        self.assertEqual(self.editor.project.clip(clip).duration_ms, 15_000)

    def test_add_tracks_and_track_flags_are_undoable(self):
        track_id = self.editor.add_track("Audio")
        self.assertEqual(self.editor.project.track(track_id).name, "A3")
        self.editor.set_track_state(track_id, muted=True, hidden=True, locked=True)
        self.assertTrue(self.editor.project.track(track_id).muted)
        self.editor.undo()
        self.assertFalse(self.editor.project.track(track_id).muted)
        self.editor.undo()
        self.assertNotIn(track_id, [track.id for track in self.editor.project.tracks])

    def test_project_roundtrip_and_missing_reference_are_preserved(self):
        source_id = self.source("caf\u00e9 \u753b\u50cf.mp4")
        self.editor.add_clip(source_id, "v1", in_ms=1000, duration_ms=2000)
        project_path = self.root / "edit.cutroom.json"
        save_project(self.editor.project, project_path)
        original = self.editor.project.to_dict()
        Path(self.editor.project.source(source_id).path).unlink()
        loaded = load_project(project_path)
        self.assertEqual(loaded.to_dict(), original)
        self.assertFalse(Path(loaded.source(source_id).path).exists())

    def test_relative_source_path_resolves_against_saved_project(self):
        source_id = self.source("media/clip.mp4")
        data = self.editor.project.to_dict()
        data["sources"][0]["path"] = "media/clip.mp4"
        target = self.root / "relative.cutroom.json"
        target.write_text(json.dumps(data), encoding="utf-8")
        loaded = load_project(target)
        self.assertEqual(loaded.source(source_id).path, str((self.root / "media/clip.mp4").resolve()))

    def test_relink_preserves_clip_positions_and_ids(self):
        source_id = self.source("original.mp4")
        clip_id = self.editor.add_clip(source_id, "v1", start_ms=2000, in_ms=1000, duration_ms=4000)
        original_clip = deepcopy(self.editor.project.clip(clip_id))
        Path(self.editor.project.source(source_id).path).unlink()
        replacement = deepcopy(self.editor.project.source(source_id))
        replacement.id = new_id()
        replacement.path = str(self.root / "replacement.mp4")
        replacement.name = "replacement.mp4"
        self.editor.relink_source(source_id, replacement)
        self.assertEqual(self.editor.project.clip(clip_id), original_clip)
        self.assertEqual(self.editor.project.source(source_id).name, "replacement.mp4")
        replacement.duration_ms = 1000
        before = self.editor.project.to_dict()
        with self.assertRaises(ValueError):
            self.editor.relink_source(source_id, replacement)
        self.assertEqual(self.editor.project.to_dict(), before)

    def test_relink_rejects_another_existing_source_and_wrong_type(self):
        first = self.source("first.mp4")
        second = self.source("second.mp4")
        with self.assertRaises(ValueError):
            self.editor.relink_source(first, self.editor.project.source(second))
        replacement = deepcopy(self.editor.project.source(first))
        replacement.media_type = "Audio"
        with self.assertRaises(ValueError):
            self.editor.relink_source(first, replacement)

    def test_failed_atomic_save_preserves_previous_save_and_source_bytes(self):
        source_id = self.source()
        source_path = Path(self.editor.project.source(source_id).path)
        source_contents = source_path.read_bytes()
        target = self.root / "edit.cutroom.json"
        save_project(self.editor.project, target)
        previous = target.read_bytes()
        self.editor.add_clip(source_id, "v1", duration_ms=2000)
        with patch("project_store.os.replace", side_effect=PermissionError("simulated failed replacement")):
            with self.assertRaises(PermissionError):
                save_project(self.editor.project, target)
        self.assertEqual(target.read_bytes(), previous)
        self.assertEqual(source_path.read_bytes(), source_contents)
        self.assertEqual(list(self.root.glob("*.tmp")), [])
        self.assertEqual(load_project(target).duration_ms, 0)

    def test_save_cannot_overwrite_a_source(self):
        source_id = self.source()
        source_path = Path(self.editor.project.source(source_id).path)
        original = source_path.read_bytes()
        with self.assertRaises(ValueError):
            save_project(self.editor.project, source_path)
        self.assertEqual(source_path.read_bytes(), original)

    def test_schema_rejects_future_versions_invalid_bounds_and_bad_references(self):
        source_id = self.source()
        self.editor.add_clip(source_id, "v1", duration_ms=2000)
        initial = self.editor.project.to_dict()
        mutations = (
            lambda data: data.update(schema_version=999),
            lambda data: data.update(schema_version=True),
            lambda data: data.update(timebase="frames"),
            lambda data: data["clips"][0].update(source_id="unknown"),
            lambda data: data["clips"][0].update(track_id=[]),
            lambda data: data["clips"][0].update(in_ms=9900),
            lambda data: data["clips"][0].update(duration_ms=True),
            lambda data: data["sources"][0].update(has_audio="yes"),
            lambda data: data["sources"].append(deepcopy(data["sources"][0])),
        )
        for mutate in mutations:
            with self.subTest(mutation=mutate):
                data = deepcopy(initial)
                mutate(data)
                with self.assertRaises(ValueError):
                    Project.from_dict(data)

    def test_recovery_rotates_restores_skips_corruption_and_leaves_manual_save(self):
        source_id = self.source()
        manual = self.root / "manual.cutroom.json"
        save_project(self.editor.project, manual)
        saved_bytes = manual.read_bytes()
        store = RecoveryStore(self.root / "recovery", keep=3)
        self.editor.add_clip(source_id, "v1", duration_ms=2000)
        for index in range(5):
            self.editor.set_sequence_settings(width=1920, height=1080, fps=30, name=f"Recovered {index}")
            store.snapshot(self.editor.project, str(manual))
        candidates = store.candidates()
        self.assertEqual(len(candidates), 3)
        recovered, origin = store.load_snapshot(candidates[0].path)
        self.assertEqual(recovered.name, "Recovered 4")
        self.assertEqual(recovered.duration_ms, 2000)
        self.assertEqual(origin, str(manual.resolve()))
        corrupt = store.directory / f"{self.editor.project.id}-9999999999999999999-aaaaaaaa.recovery.json"
        corrupt.write_text("{bad json", encoding="utf-8")
        self.assertEqual(len(store.candidates()), 3)
        self.assertEqual(manual.read_bytes(), saved_bytes)
        store.discard(self.editor.project.id)
        self.assertEqual(store.candidates(), [])
        self.assertEqual(manual.read_bytes(), saved_bytes)

    def test_recovery_cleanup_is_confined_to_owned_files(self):
        store = RecoveryStore(self.root / "recovery")
        store.snapshot(self.editor.project, None)
        unrelated = store.directory / "user-notes.txt"
        unrelated.write_text("keep", encoding="utf-8")
        outside = self.root / "outside.recovery.json"
        outside.write_text("keep", encoding="utf-8")
        with self.assertRaises(ValueError):
            store.load_snapshot(outside)
        with self.assertRaises(ValueError):
            store.discard("../outside")
        store.discard(self.editor.project.id)
        self.assertTrue(unrelated.exists())
        self.assertTrue(outside.exists())


if __name__ == "__main__":
    unittest.main()
