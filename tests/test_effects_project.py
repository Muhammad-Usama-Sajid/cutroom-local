"""Portable M2 edits and schema migration, including temporal continuity."""

from copy import deepcopy
from pathlib import Path
import tempfile
import unittest

from effects import Effect, Graphic, Keyframe, effect_value, new_effect
from project import Editor, MAX_TIME_MS, Project, Source, SCHEMA_VERSION
from project_store import RecoveryStore, load_project, save_project


class EffectsProjectTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom_effects_model_")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.editor = Editor()
        path = self.root / "original.mp4"
        path.write_bytes(b"unchanged source fixture")
        self.source_id = self.editor.add_source(Source("source", str(path), path.name, "Video", 30_000, True, True, 320, 180, 30))
        self.clip_id = self.editor.add_clip(self.source_id, "v1", duration_ms=10_000)
        self.editor.mark_saved()

    def test_v1_projects_migrate_with_defaults_and_retain_deduplication(self):
        data = self.editor.project.to_dict()
        data["schema_version"] = 1
        del data["markers"]
        for source in data["sources"]:
            for name in ("graphic", "source_in_ms", "source_out_ms"):
                del source[name]
        for clip in data["clips"]:
            del clip["effects"]
            del clip["effect_offset_ms"]
        loaded = Project.from_dict(data)
        self.assertEqual(loaded.to_dict()["schema_version"], SCHEMA_VERSION)
        self.assertEqual(loaded.clips[0].effects, [])
        editor = Editor(loaded)
        self.assertEqual(editor.add_source(deepcopy(loaded.sources[0])), self.source_id)
        self.assertEqual(len(editor.project.sources), 1)

    def test_order_bypass_copy_and_paste_are_independent_and_undoable(self):
        crop_id = self.editor.add_effect(self.clip_id, "crop")
        color_id = self.editor.add_effect(self.clip_id, "color")
        self.editor.update_effect(self.clip_id, crop_id, {"left": 0.1})
        self.editor.set_effect_enabled(self.clip_id, color_id, False)
        self.editor.move_effect(self.clip_id, color_id, -1)
        self.assertEqual([item.id for item in self.editor.project.clip(self.clip_id).effects], [color_id, crop_id])
        second = self.editor.add_clip(self.source_id, "v2", duration_ms=4000)
        copied = self.editor.copy_effects(self.clip_id)
        self.editor.paste_effects(second, copied)
        copied[1].params["left"] = 0.9
        effects = self.editor.project.clip(second).effects
        self.assertFalse(effects[0].enabled)
        self.assertEqual(effects[1].params["left"], 0.1)
        self.assertNotEqual(effects[1].id, crop_id)
        self.editor.undo()
        self.assertEqual(self.editor.project.clip(second).effects, [])
        self.editor.redo()
        self.assertEqual(len(self.editor.project.clip(second).effects), 2)

    def test_numeric_animation_hold_linear_and_ease(self):
        effect = new_effect("transform")
        effect.keyframes["x"] = [Keyframe(0, 0), Keyframe(1000, 100)]
        self.assertEqual(effect_value(effect, "x", -100), 0)
        self.assertEqual(effect_value(effect, "x", 250), 25)
        self.assertEqual(effect_value(effect, "x", 2000), 100)
        effect.keyframes["x"][0].interpolation = "hold"
        self.assertEqual(effect_value(effect, "x", 999), 0)
        self.assertEqual(effect_value(effect, "x", 1000), 100)
        effect.keyframes["x"][0].interpolation = "ease_in_out"
        self.assertAlmostEqual(effect_value(effect, "x", 250), 15.625)

    def test_keyframes_update_remove_and_reject_unsafe_data_atomically(self):
        effect_id = self.editor.add_effect(self.clip_id, "transform")
        self.editor.set_keyframe(self.clip_id, effect_id, "x", 500, 20)
        self.editor.set_keyframe(self.clip_id, effect_id, "x", 500, 40, "hold")
        effect = self.editor.project.clip(self.clip_id).effects[0]
        self.assertEqual(effect.keyframes["x"], [Keyframe(500, 40, "hold")])
        before = self.editor.project.to_dict()
        revision = self.editor.revision
        for operation in (
            lambda: self.editor.update_effect(self.clip_id, effect_id, {"scale": float("nan")}),
            lambda: self.editor.update_effect(self.clip_id, effect_id, {"expression": "__import__('os')"}),
            lambda: self.editor.set_keyframe(self.clip_id, effect_id, "x", -MAX_TIME_MS - 1, 0),
            lambda: self.editor.set_keyframe(self.clip_id, effect_id, "anchor_x", 0, 1.5),
            lambda: self.editor.set_keyframe(self.clip_id, effect_id, "x", 0, 0, "script"),
        ):
            with self.assertRaises(ValueError):
                operation()
            self.assertEqual(self.editor.project.to_dict(), before)
            self.assertEqual(self.editor.revision, revision)
        self.editor.remove_keyframe(self.clip_id, effect_id, "x", 500)
        self.assertEqual(self.editor.project.clip(self.clip_id).effects[0].keyframes["x"], [])

    def test_splits_and_trims_preserve_eased_curve_and_fade_end(self):
        effect_id = self.editor.add_effect(self.clip_id, "transform")
        self.editor.set_keyframe(self.clip_id, effect_id, "x", 0, 0, "ease_in_out")
        self.editor.set_keyframe(self.clip_id, effect_id, "x", 10_000, 100)
        self.editor.add_effect(self.clip_id, "fade")
        original = deepcopy(self.editor.project.clip(self.clip_id))
        right_id = self.editor.split_clip(self.clip_id, 3000)
        right = self.editor.project.clip(right_id)
        self.assertEqual(right.effect_offset_ms, 3000)
        self.assertEqual(right.effects[1].params["end_ms"], 10_000)
        for local in (0, 300, 3000, 6000):
            self.assertAlmostEqual(effect_value(right.effects[0], "x", local + right.effect_offset_ms), effect_value(original.effects[0], "x", local + 3000))
        self.editor.trim_clip(right_id, 4000, 9000)
        trimmed = self.editor.project.clip(right_id)
        self.assertEqual(trimmed.effect_offset_ms, 4000)
        self.assertEqual(trimmed.effects[1].params["end_ms"], 10_000)
        self.assertAlmostEqual(effect_value(trimmed.effects[0], "x", 1000 + trimmed.effect_offset_ms), 50)

    def test_ripple_split_retains_effect_stack_and_original_clock(self):
        overlay = self.editor.add_clip(self.source_id, "v2", duration_ms=15_000)
        effect_id = self.editor.add_effect(overlay, "transform")
        self.editor.set_keyframe(overlay, effect_id, "opacity", 0, 0)
        self.editor.set_keyframe(overlay, effect_id, "opacity", 15_000, 1)
        self.editor.move_clip(self.clip_id, 3000)
        self.editor.trim_clip(self.clip_id, 0, 2000)
        self.editor.remove_clip(self.clip_id, ripple=True)
        clips = sorted(self.editor.project.clips, key=lambda clip: clip.start_ms)
        self.assertEqual(len(clips), 2)
        self.assertEqual(clips[1].effect_offset_ms, 5000)
        self.assertEqual(clips[1].in_ms, 5000)
        self.assertEqual(clips[1].effects[0].id, effect_id)
        self.assertAlmostEqual(effect_value(clips[1].effects[0], "opacity", 5000), 1 / 3)

    def test_graphics_roundtrip_and_editing_one_split_instance_is_independent(self):
        graphic = Graphic(text="Name \u0627\u0631\u062f\u0648", background="#223344")
        clip_id = self.editor.add_graphic(graphic, "v2", start_ms=1000, duration_ms=5000)
        right_id = self.editor.split_clip(clip_id, 3000)
        changed = deepcopy(graphic)
        changed.text = "Changed"
        self.editor.update_graphic(right_id, changed)
        left_source = self.editor.project.source(self.editor.project.clip(clip_id).source_id)
        right_source = self.editor.project.source(self.editor.project.clip(right_id).source_id)
        self.assertNotEqual(left_source.id, right_source.id)
        self.assertEqual(left_source.graphic.text, graphic.text)
        self.assertEqual(right_source.graphic.text, "Changed")
        target = self.root / "graphics.cutroom.json"
        save_project(self.editor.project, target)
        loaded = load_project(target)
        self.assertEqual(loaded.to_dict(), self.editor.project.to_dict())
        self.assertEqual(loaded.source(left_source.id).path, "")
        recovery = RecoveryStore(self.root / "recovery")
        recovered, _ = recovery.load_snapshot(recovery.snapshot(loaded, str(target)))
        self.assertEqual(recovered.to_dict(), loaded.to_dict())

    def test_effect_schema_rejects_unknown_effects_and_malformed_nested_records(self):
        effect_id = self.editor.add_effect(self.clip_id, "transform")
        self.editor.set_keyframe(self.clip_id, effect_id, "x", 0, 0)
        original = self.editor.project.to_dict()
        for change in (
            lambda data: data["clips"][0]["effects"][0].update(kind="eval"),
            lambda data: data["clips"][0]["effects"][0].update(kind=[]),
            lambda data: data["clips"][0]["effects"][0]["keyframes"]["x"][0].update(interpolation=[]),
            lambda data: data["clips"][0]["effects"][0]["params"].update(scale=0),
            lambda data: data["clips"][0].update(effect_offset_ms=True),
        ):
            data = deepcopy(original)
            change(data)
            with self.assertRaises(ValueError):
                Project.from_dict(data)

    def test_source_ranges_rename_and_markers_are_saved_without_path_change(self):
        path = self.editor.project.source(self.source_id).path
        self.editor.rename_source(self.source_id, "Interview A")
        self.editor.set_source_range(self.source_id, 2000, 6500)
        added = self.editor.add_clip(self.source_id, "v2")
        clip = self.editor.project.clip(added)
        self.assertEqual((clip.in_ms, clip.out_ms), (2000, 6500))
        marker = self.editor.add_marker(3500, "Quote")
        self.assertEqual(self.editor.project.source(self.source_id).path, path)
        self.assertEqual(self.editor.project.markers[0].id, marker)
        self.editor.remove_marker(marker)
        self.assertEqual(self.editor.project.markers, [])
        self.editor.undo()
        self.assertEqual(self.editor.project.markers[0].name, "Quote")

    def test_slip_roll_and_slide_keep_correct_ranges_and_undo(self):
        self.editor.trim_clip(self.clip_id, 2000, 6000)
        middle = self.editor.add_clip(self.source_id, "v1", in_ms=8000, duration_ms=4000)
        last = self.editor.add_clip(self.source_id, "v1", in_ms=14000, duration_ms=4000)
        self.editor.slip_clip(middle, 1000)
        clip = self.editor.project.clip(middle)
        self.assertEqual((clip.start_ms, clip.in_ms, clip.duration_ms), (4000, 9000, 4000))
        self.editor.roll_edit(self.clip_id, 4500)
        self.assertEqual(self.editor.project.clip(self.clip_id).duration_ms, 4500)
        self.assertEqual((self.editor.project.clip(middle).start_ms, self.editor.project.clip(middle).in_ms), (4500, 9500))
        self.editor.slide_clip(middle, 500)
        self.assertEqual((self.editor.project.clip(middle).start_ms, self.editor.project.clip(middle).in_ms), (5000, 9500))
        self.assertEqual((self.editor.project.clip(last).start_ms, self.editor.project.clip(last).in_ms), (8500, 14500))
        self.assertEqual(self.editor.project.duration_ms, 12_000)
        self.editor.undo()
        self.assertEqual(self.editor.project.clip(middle).start_ms, 4500)

    def test_advanced_edits_reject_bounds_and_locks_without_partial_changes(self):
        before = self.editor.project.to_dict()
        for operation in (
            lambda: self.editor.slip_clip(self.clip_id, -100),
            lambda: self.editor.roll_edit(self.clip_id, 9000),
            lambda: self.editor.slide_clip(self.clip_id, 100),
        ):
            with self.assertRaises(ValueError):
                operation()
            self.assertEqual(self.editor.project.to_dict(), before)
        self.editor.set_track_state("v1", locked=True)
        before = self.editor.project.to_dict()
        for operation in (
            lambda: self.editor.add_effect(self.clip_id, "color"),
            lambda: self.editor.slip_clip(self.clip_id, 10),
            lambda: self.editor.ripple_trim(self.clip_id, 0, 5000),
        ):
            with self.assertRaises(ValueError):
                operation()
            self.assertEqual(self.editor.project.to_dict(), before)

    def test_ripple_trim_shortens_or_extends_all_tracks_with_exact_mapping(self):
        later = self.editor.add_clip(self.source_id, "v1", in_ms=10_000, duration_ms=4000)
        sound = self.editor.add_clip(self.source_id, "a1", duration_ms=20_000)
        self.editor.add_marker(12_000, "After")
        self.editor.ripple_trim(self.clip_id, 1000, 9000)
        self.assertEqual(self.editor.project.clip(later).start_ms, 8000)
        audio = sorted((clip for clip in self.editor.project.clips if clip.track_id == "a1"), key=lambda clip: clip.start_ms)
        self.assertEqual([(c.start_ms, c.in_ms, c.duration_ms) for c in audio], [(0, 0, 8000), (8000, 10000, 10000)])
        self.assertEqual(self.editor.project.markers[0].position_ms, 10_000)
        self.editor.undo()
        self.editor.ripple_trim(self.clip_id, 0, 12_000)
        self.assertEqual(self.editor.project.clip(later).start_ms, 12_000)
        audio = sorted((clip for clip in self.editor.project.clips if clip.track_id == "a1"), key=lambda clip: clip.start_ms)
        self.assertEqual([(c.start_ms, c.in_ms, c.duration_ms) for c in audio], [(0, 0, 10000), (12000, 10000, 10000)])

    def test_earlier_extension_accepts_signed_keyframes_and_roundtrips(self):
        self.editor.remove_clip(self.clip_id)
        clip_id = self.editor.add_clip(self.source_id, "v1", in_ms=2000, duration_ms=4000)
        effect_id = self.editor.add_effect(clip_id, "transform")
        self.editor.trim_clip(clip_id, 1000, 6000)
        clip = self.editor.project.clip(clip_id)
        self.assertEqual(clip.effect_offset_ms, -1000)
        self.editor.set_keyframe(clip_id, effect_id, "x", -1000, 20, "ease_in_out")
        self.editor.set_keyframe(clip_id, effect_id, "x", 1000, 60)
        clip = self.editor.project.clip(clip_id)
        self.assertEqual(effect_value(clip.effects[0], "x", clip.effect_offset_ms), 20)
        self.assertEqual(effect_value(clip.effects[0], "x", clip.effect_offset_ms + 1000), 40)
        target = self.root / "negative_keys.cutroom.json"
        save_project(self.editor.project, target)
        reopened = load_project(target)
        self.assertEqual(reopened.to_dict(), self.editor.project.to_dict())
        self.assertEqual(reopened.clip(clip_id).effects[0].keyframes["x"][0].time_ms, -1000)

    def test_graphic_instance_rename_and_content_are_one_undo_transaction(self):
        graphic = Graphic(text="Original")
        left_id = self.editor.add_graphic(graphic, "v2", start_ms=0, duration_ms=4000, name="Original title")
        right_id = self.editor.split_clip(left_id, 2000)
        original_source_id = self.editor.project.clip(left_id).source_id
        changed = deepcopy(graphic)
        changed.text = "New content"
        revision = self.editor.revision
        self.editor.update_graphic(right_id, changed, name="Renamed title")
        self.assertEqual(self.editor.revision, revision + 1)
        right_source_id = self.editor.project.clip(right_id).source_id
        self.assertNotEqual(right_source_id, original_source_id)
        self.assertEqual(self.editor.project.source(right_source_id).name, "Renamed title")
        self.assertEqual(self.editor.project.source(original_source_id).name, "Original title")
        self.editor.undo()
        self.assertEqual(self.editor.project.clip(right_id).source_id, original_source_id)
        self.assertEqual(self.editor.project.source(original_source_id).graphic.text, "Original")
        self.editor.redo()
        self.assertEqual(self.editor.project.source(self.editor.project.clip(right_id).source_id).name, "Renamed title")


if __name__ == "__main__":
    unittest.main()
