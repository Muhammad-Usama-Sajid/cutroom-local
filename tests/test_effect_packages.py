"""Data-only effect packages, parameter links and baked expressions (effect_packages.py; plan v2 Phase C)."""

from copy import deepcopy
import json
import os
from pathlib import Path
import tempfile
import unittest
import zipfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import command_catalog
import command_fixtures
from effect_packages import (
    EXAMPLE_PACKAGE, PackageError, PackageStore, control_values, mapped_values, package_from_effects, read_package,
    validate_package, write_package,
)
from effects import Effect
import media_engine
from project import SCHEMA_VERSION, Editor, Project, clone_data

command_catalog.install_commands()
PACKAGE = EXAMPLE_PACKAGE
KEY = "cutroom.starter/soft-pulse"


def chains(project, clip_id):
    clip = project.clip(clip_id)
    return [media_engine._effect_filters(effect, clip, project, 1920, 1080, f"fx{index}")
            for index, effect in enumerate(clip.effects)]


class _Folder(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self._tmp.name)
        self.store = PackageStore(self.folder / "installed")

    def tearDown(self):
        self._tmp.cleanup()

    def write(self, data, name="package.cutroomfx") -> Path:
        path = self.folder / name
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    def editor(self):
        editor, refs = command_fixtures.basic()
        editor.effect_package_store = self.store
        return editor, refs


class RoundTripTests(_Folder):
    def test_save_install_apply_gives_the_same_filter_chain(self):
        editor, refs = self.editor()
        clip_id = refs["v1b"]  # Transform with scale keys at 0 and 2 s.
        blur = editor.add_effect(clip_id, "blur")
        editor.update_effect(clip_id, blur, {"radius": 3.0})
        color = editor.add_effect(clip_id, "color")
        editor.update_effect(clip_id, color, {"saturation": 1.4, "exposure": -0.2})
        clip = editor.project.clip(clip_id)
        original = chains(editor.project, clip_id)
        data = package_from_effects(clip.effects, duration_ms=clip.duration_ms, offset_ms=clip.effect_offset_ms,
                                    package_id="test.look", name="My look", author="Tester", licence="CC0-1.0",
                                    controls=[{"layer": 1, "param": "radius", "name": "Blur amount"}])
        path = write_package(data, self.folder / "look.cutroomfx", preview=command_fixtures._TINY_PNG)
        self.assertTrue(zipfile.is_zipfile(path), "With a preview the package is a zip")
        installed = self.store.install(path)
        self.assertEqual(installed["id"], "test.look")
        self.assertIsNotNone(self.store.preview_path("test.look"))

        other, other_refs = self.editor()
        target = other_refs["v1b"]
        other.remove_effect(target, other_refs["transform"])
        other.apply_effect_package(target, "test.look/effect")
        self.assertEqual(chains(other.project, target), original)
        applied = other.project.clip(target).effects
        self.assertEqual([effect.kind for effect in applied], ["transform", "blur", "color"])
        self.assertEqual(applied[0].rig["package"]["definition"]["controls"][0]["name"], "Blur amount")
        self.assertEqual(applied[0].rig["controls"], {"Blur amount": 3.0}, "The control starts at the saved value")

    def test_the_starter_package_is_built_in_without_writing_to_the_library(self):
        self.assertEqual([package["id"] for package in self.store.packages()], ["cutroom.starter"])
        self.assertFalse((self.folder / "installed").exists(), "Nothing is written to the owner's library")
        editor, refs = self.editor()
        editor.apply_effect_package(refs["v1b"], KEY)
        self.assertEqual(editor.project.clip(refs["v1b"]).effects[-2].params["radius"], 5.0)

    def test_applied_package_survives_save_and_load_in_schema_18(self):
        editor, refs = self.editor()
        self.store.install(self.write(PACKAGE))
        editor.apply_effect_package(refs["v1b"], KEY, {"Strength": 30})
        data = editor.project.to_dict()
        self.assertGreaterEqual(SCHEMA_VERSION, 18, "Schema 18 introduced Effect.rig")  # 19: caption emphasis.
        self.assertEqual(data["schema_version"], SCHEMA_VERSION)
        loaded = Project.from_dict(json.loads(json.dumps(data)))
        self.assertEqual(loaded, editor.project)
        old = deepcopy(data)
        old["schema_version"] = 17
        for clip in old["clips"]:
            for effect in clip["effects"]:
                effect.pop("rig")
        self.assertIsNone(Project.from_dict(old).clip(refs["v1b"]).effects[-1].rig, "Older files load with None")


class ControlTests(_Folder):
    def test_named_control_maps_onto_its_targets(self):
        entry = validate_package(PACKAGE)["effects"][0]
        self.assertEqual(mapped_values(entry, control_values(entry, {"Strength": 70})), {(0, "radius"): 7.0})
        self.assertEqual(control_values(entry, None), {"Strength": 50})
        eased = deepcopy(PACKAGE)
        target = eased["effects"][0]["controls"][0]["targets"][0]
        target["curve"] = "ease_in"
        eased["effects"][0]["controls"][0]["targets"].append({"layer": 1, "param": "rotation", "from": 0, "to": 90})
        entry = validate_package(eased)["effects"][0]
        self.assertEqual(mapped_values(entry, {"Strength": 70}), {(0, "radius"): 4.9, (1, "rotation"): 63.0})
        with self.assertRaises(PackageError):
            control_values(entry, {"Strength": 101})
        with self.assertRaises(PackageError):
            control_values(entry, {"Speed": 1})

    def test_apply_is_one_undo_and_a_control_change_bakes_again(self):
        editor, refs = self.editor()
        self.store.install(self.write(PACKAGE))
        clip_id = refs["v1b"]
        before = clone_data(editor.project)
        group = editor.apply_effect_package(clip_id, KEY, {"Strength": 50})
        effects = editor.project.clip(clip_id).effects
        blur, transform = effects[-2], effects[-1]
        self.assertEqual(blur.params["radius"], 5.0)
        self.assertEqual(transform.keyframes["scale"][0].time_ms, 0)
        self.assertEqual(transform.keyframes["scale"][-1].time_ms, 10000)
        self.assertEqual(len(transform.keyframes["opacity"]), 301, "A key per frame of the 10 s clip at 30 fps")
        old_opacity = [key.value for key in transform.keyframes["opacity"]]
        editor.undo()
        self.assertEqual(editor.project, before, "Apply is one undo step")
        editor.redo()

        ids = [effect.id for effect in editor.project.clip(clip_id).effects]
        editor.set_package_controls(clip_id, group, {"Strength": 90})
        effects = editor.project.clip(clip_id).effects
        self.assertEqual([effect.id for effect in effects], ids, "The layers keep their ids and places")
        self.assertEqual(effects[-2].params["radius"], 9.0)
        self.assertNotEqual([key.value for key in effects[-1].keyframes["opacity"]], old_opacity,
                            "The expression that uses Strength was baked again")
        self.assertEqual(effects[-2].rig["controls"], {"Strength": 90})
        editor.undo()
        self.assertEqual(editor.project.clip(clip_id).effects[-2].params["radius"], 5.0)

    def test_a_transition_entry_goes_at_the_clip_edge(self):
        data = deepcopy(PACKAGE)
        data["effects"][0].update(type="transition", duration_ms=1000)
        self.store.install(self.write(data))
        editor, refs = self.editor()
        editor.apply_effect_package(refs["v1b"], KEY, edge="out")
        scale = editor.project.clip(refs["v1b"]).effects[-1].keyframes["scale"]
        self.assertEqual([key.time_ms for key in scale], [9000, 10000])


class HostilePackageTests(_Folder):
    def refused(self, data, words):
        with self.assertRaises(PackageError) as caught:
            read_package(self.write(data) if not isinstance(data, Path) else data)
        self.assertIn(words, str(caught.exception))

    def test_bad_packages_are_refused_in_plain_words(self):
        def changed(edit):
            data = deepcopy(PACKAGE)
            edit(data)
            return data
        layer = lambda data: data["effects"][0]["layers"][0]  # noqa: E731
        self.refused(changed(lambda d: d.update(format_version=2)), "needs a newer Cutroom")
        self.refused(changed(lambda d: d.update(format_version="1")), "format version")
        self.refused(changed(lambda d: d.update(format="something")), "not a Cutroom effect package")
        self.refused(changed(lambda d: layer(d).update(kind="__import__('os')")), "not an effect this Cutroom has")
        self.refused(changed(lambda d: layer(d).update(kind="lut")), "cannot hold this effect")
        self.refused(changed(lambda d: layer(d)["params"].update(radius=999)), "between")
        self.refused(changed(lambda d: layer(d)["params"].update(radius="os.system('x')")), "between")
        self.refused(changed(lambda d: d.update(script="print(1)")), "unknown fields")
        self.refused(changed(lambda d: d["effects"][0]["layers"][1]["expressions"].update(
            opacity="__import__('os').system('dir')")), "not")
        self.refused(changed(lambda d: d["effects"][0]["layers"][1]["expressions"].update(opacity="open(1)")),
                     "not an allowed function")
        self.refused(changed(lambda d: d["effects"][0]["layers"][1]["keyframes"]["scale"][0].update(t=1.5)),
                     "between")
        self.refused(changed(lambda d: d["effects"][0]["controls"][0]["targets"][0].update(layer=7)), "layer")
        self.refused(changed(lambda d: d["effects"][0].update(layers=[layer(d)] * 17)), "layers")

    def test_nan_huge_and_nested_files_are_refused(self):
        text = json.dumps(PACKAGE).replace('"radius": 2.0', '"radius": NaN')
        nan = self.folder / "nan.cutroomfx"
        nan.write_text(text, encoding="utf-8")
        self.refused(nan, "not a number")
        huge = self.folder / "huge.cutroomfx"
        huge.write_bytes(b" " * (3 * 1024 * 1024))
        self.refused(huge, "too large")
        nested = deepcopy(PACKAGE)
        nested["description"] = json.loads("[" * 30 + "]" * 30)
        self.refused(nested, "nested too deeply")
        very = self.folder / "very.cutroomfx"
        very.write_text("[" * 200_000 + "]" * 200_000, encoding="utf-8")
        with self.assertRaises(PackageError):
            read_package(very)

    def test_zip_with_other_files_is_refused(self):
        path = self.folder / "extra.cutroomfx"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("package.json", json.dumps(PACKAGE))
            archive.writestr("../evil.py", "print(1)")
        self.refused(path, "only package.json and preview.png")


class LinkAndExpressionTests(unittest.TestCase):
    def setUp(self):
        self.editor, self.refs = command_fixtures.basic()

    def test_bake_on_a_29_97_grid_is_one_undo_and_rebakes(self):
        editor, refs = self.editor, self.refs
        editor.set_sequence_settings(width=1920, height=1080, fps="30000/1001")
        editor = Editor(editor.project)
        before = clone_data(editor.project)
        count = editor.bake_expression(refs["v1b"], refs["transform"], "rotation", "f")
        keys = editor.project.clip(refs["v1b"]).effects[0].keyframes["rotation"]
        self.assertEqual(count, 300)  # 10 s at 29.97 fps: frames 0..299.
        self.assertEqual([key.time_ms for key in keys[:4]], [0, 33, 67, 100])
        self.assertEqual(keys[299].value, 299.0)
        self.assertEqual(editor.project.clip(refs["v1b"]).effects[0].rig["expressions"]["rotation"]["expression"], "f")
        editor.undo()
        self.assertEqual(editor.project, before, "Bake is one undo step")
        with self.assertRaises(ValueError):
            editor.bake_expression(refs["v1b"], refs["transform"], "rotation", "os.getcwd()")
        with self.assertRaises(ValueError):
            editor.bake_expression(refs["v1b"], refs["transform"], "anchor_q", "1")

    def test_link_to_another_clip_value_with_scale_and_delay(self):
        editor, refs = self.editor, self.refs
        source = editor.add_effect(refs["v1a"], "transform")
        editor.replace_keyframes(refs["v1a"], source, {"x": [[0, 0.0], [1000, 100.0]]})
        title_fx = editor.add_effect(refs["title"], "transform")
        editor.link_parameter(refs["title"], title_fx, "opacity", refs["v1a"], source_effect_id=source,
                              source_parameter="x", scale=0.01, offset=0.0)
        keys = {key.time_ms: key.value for key in editor.project.clip(refs["title"]).effects[0].keyframes["opacity"]}
        self.assertAlmostEqual(keys[500], 0.5)
        self.assertAlmostEqual(keys[1000], 1.0)
        editor.link_parameter(refs["title"], title_fx, "opacity", refs["v1a"], source_effect_id=source,
                              source_parameter="x", scale=0.01, delay_frames=3)
        keys = {key.time_ms: key.value for key in editor.project.clip(refs["title"]).effects[0].keyframes["opacity"]}
        self.assertAlmostEqual(keys[500], 0.4, places=3)
        # The followed value changes: Re-bake catches up.
        editor.replace_keyframes(refs["v1a"], source, {"x": [[0, 0.0], [1000, 50.0]]})
        self.assertEqual(editor.rebake_expressions(refs["title"]), 1)
        keys = {key.time_ms: key.value for key in editor.project.clip(refs["title"]).effects[0].keyframes["opacity"]}
        self.assertAlmostEqual(keys[600], 0.25, places=3)
        with self.assertRaises(ValueError):
            editor.link_parameter(refs["title"], title_fx, "opacity", refs["title"], source_effect_id=title_fx,
                                  source_parameter="opacity")

    def test_link_to_a_synthetic_sound_envelope(self):
        editor, refs = self.editor, self.refs
        read = []
        editor.audio_envelope_reader = lambda path: read.append(path) or bytes([0] * 100 + [255] * 100 + [51] * 800)
        title_fx = editor.add_effect(refs["title"], "transform")
        editor.link_parameter(refs["title"], title_fx, "opacity", refs["v1a"], source="audio")
        keys = {key.time_ms: key.value for key in editor.project.clip(refs["title"]).effects[0].keyframes["opacity"]}
        self.assertEqual(keys[500], 0.0)
        self.assertEqual(keys[1500], 1.0)
        self.assertAlmostEqual(keys[3000], 0.2)
        self.assertEqual([Path(path) for path in read], [Path("C:/cutroom-fixture/talk.mp4")],
                         "The envelope is read once, from the clip's media")
        with self.assertRaises(ValueError) as caught:
            editor.link_parameter(refs["title"], title_fx, "opacity", refs["title"], source="audio")
        self.assertIn("no sound", str(caught.exception))

    def test_a_bad_rig_is_refused_when_a_project_loads(self):
        data = self.editor.project.to_dict()
        effect = data["clips"][0]["effects"][0]
        effect["rig"] = {"expressions": {"exposure": {"expression": "1"}}}  # Exposure is not animatable.
        with self.assertRaises(ValueError):
            Project.from_dict(data)
        self.assertIsInstance(Effect("a", "blur"), Effect)


if __name__ == "__main__":
    unittest.main()
