"""Template format version 2 (docs/TEMPLATE_FORMAT_V2.md; order of work step 11): the validator reports every
problem at once and accepts the two examples; instantiation applies values by layer name, expands a repeater,
retimes the duration like template_fields and fits another aspect; the Brand Kit binding; previews through
Cutroom's own renderer; the library store with its atomic saves, bundled assets and safe .zip exchange; the
Graphic.template record on instances; the planner's prompt text; the values widget."""

from copy import deepcopy
import json
import os
from pathlib import Path
import tempfile
import unittest
import zipfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

from command_fixtures import brand_kit_fixture
from composition_data import checked_project
from effects import Graphic, graphic_from_dict
from project import Project
import template_format as tf
from template_format import EXAMPLES, TemplateError, TemplateStore


def _picture(path: Path, width=64, height=32, colour="#d02020") -> Path:
    image = QImage(width, height, QImage.Format.Format_ARGB32)
    image.fill(QColor(colour))
    assert image.save(str(path))
    return path


def _layer(project, name):
    sources = [source for source in project.sources if source.name == name]
    assert len(sources) == 1, name
    return sources[0]


class ValidatorTests(unittest.TestCase):
    def test_the_examples_are_valid_and_normalized(self):
        self.assertEqual([t["name"] for t in EXAMPLES], ["Lower third", "Numbered steps on a line"])
        for template in EXAMPLES:
            with self.subTest(template=template["name"]):
                self.assertEqual(tf.problems(template), [])
                normalized = tf.validate(template)
                self.assertRegex(normalized["id"], r"^tpl-[0-9a-f]{12}$")
                self.assertTrue(all("label" in p for p in normalized["parameters"]))
        self.assertEqual(tf.example_template("Lower third")["id"], EXAMPLES[0]["id"])
        self.assertGreater(len(tf.FORMAT_SPEC), 1500)
        self.assertIn("repeater", tf.FORMAT_SPEC)

    def test_every_problem_is_reported_in_one_error(self):
        bad = deepcopy(EXAMPLES[1])
        bad["format"] = "something"
        bad["id"] = "not-an-id"
        bad["name"] = "x" * 81
        bad["aspects"] = ["16:9", "3:2"]
        bad["duration_ms"] = 100
        bad["source"] = "magic"
        bad["parameters"][0]["targets"] = [{"layer": "Nowhere", "property": "text"}]
        bad["parameters"][1]["default"] = "blue"
        bad["parameters"][4]["default"] = 999
        bad["parameters"][3]["default"] = "../secret.png"
        bad["parameters"][7]["group"] = "Missing group"
        bad["parameters"][7]["max_items"] = 99
        bad["parameters"].append({"key": "Bad Key", "kind": "sparkle", "default": 1})
        bad["parameters"].append({"key": "size", "kind": "number", "default": 1, "min": 0, "max": 2,
                                  "targets": [{"layer": "Title", "property": "text"}]})
        with self.assertRaises(TemplateError) as caught:
            tf.validate(bad)
        lines = str(caught.exception).splitlines()
        self.assertEqual(lines, caught.exception.problems)
        self.assertGreaterEqual(len(lines), 12, lines)
        for expected in ("format", "id is tpl-", "name is 1 to 80", "aspects", "duration_ms", "source is one of",
                         "no layer named 'Nowhere'", "#rrggbb", "999", "'..'", "Missing group", "max_items",
                         "unknown kind 'sparkle'", "used twice", "cannot set 'text'"):
            self.assertTrue(any(expected in line for line in lines), f"{expected!r} missing in:\n" + "\n".join(lines))
        self.assertEqual(tf.problems("not a template"), ["A template is a JSON object."])

    def test_an_unknown_target_layer_and_a_wrong_layer_type_are_reported(self):
        template = deepcopy(EXAMPLES[0])
        template["parameters"][0]["targets"].append({"layer": "Ghost", "property": "text"})
        template["parameters"][2]["targets"].append({"layer": "Name", "property": "path"})
        found = tf.problems(template)
        self.assertTrue(any("Ghost" in line for line in found), found)
        self.assertTrue(any("cannot set 'path'" in line for line in found), found)
        duplicate = deepcopy(EXAMPLES[0])
        duplicate["composition"]["sources"][1]["name"] = "Name"
        self.assertTrue(any("2 layers are named 'Name'" in line for line in tf.problems(duplicate)))
        wrong_shape = deepcopy(EXAMPLES[0])
        wrong_shape["aspects"] = ["1:1", "9:16"]
        self.assertTrue(any("not the shape of 1:1" in line for line in tf.problems(wrong_shape)))

    def test_values_are_checked_and_refused_out_of_range_in_one_message(self):
        lower = EXAMPLES[0]
        self.assertEqual(tf.check_values(lower, {"size": 80.0, "accent": "#ABCDEF", "name": "Amina"}),
                         {"size": 80, "accent": "#abcdef", "name": "Amina"})
        with self.assertRaises(TemplateError) as caught:
            tf.check_values(lower, {"size": 1000, "nope": 1, "accent": "red", "length": 100, "name": "x" * 61})
        lines = caught.exception.problems
        self.assertEqual(len(lines), 5, lines)
        for expected in ("'size': 1000 is outside 24..160", "Unknown value 'nope'", "'accent'", "'length'", "'name'"):
            self.assertTrue(any(expected in line for line in lines), expected)
        steps = EXAMPLES[1]
        with self.assertRaisesRegex(TemplateError, "0 items given; 1 to 12"):
            tf.check_values(steps, {"steps": []})
        with self.assertRaisesRegex(TemplateError, "unknown key"):
            tf.check_values(steps, {"steps": [{"label": "A", "colour": "x"}]})
        checked = tf.check_values(steps, {"steps": [{"label": "Only"}]})
        self.assertEqual(checked, {"steps": [{"label": "Only", "picture": ""}]}, "Items are completed with defaults")
        self.assertEqual(tf.defaults(steps)["steps"][0], {"label": "Record", "picture": ""})


class InstantiateTests(unittest.TestCase):
    def test_values_reach_their_layers_by_name(self):
        project = checked_project(tf.instantiate(EXAMPLES[0], {"name": "Amina", "accent": "#ff0000", "size": 80,
                                                               "font": "Arial", "text_color": "#101010"}))
        self.assertEqual(project.width, 1920)
        self.assertEqual(_layer(project, "Name").graphic.text, "Amina")
        self.assertEqual(_layer(project, "Name").graphic.font_size, 80.0)
        self.assertEqual(_layer(project, "Name").graphic.font_family, "Arial")
        self.assertEqual(_layer(project, "Role").graphic.color, "#101010")
        self.assertEqual(_layer(project, "Accent").graphic.color, "#ff0000")
        self.assertEqual(_layer(project, "Card").graphic.color, "#2358a8", "Untouched values keep their defaults")
        self.assertNotEqual(project.id, EXAMPLES[0]["composition"]["id"], "An instance is its own project")

    def test_the_duration_keeps_intro_keys_and_moves_outro_keys(self):
        project = checked_project(tf.instantiate(EXAMPLES[0], {"length": 8000}))
        self.assertEqual(project.duration_ms, 8000)
        group = next(clip for clip in project.clips if clip.is_group)
        self.assertEqual([k.time_ms for k in group.effects[0].keyframes["opacity"]], [0, 300, 7700, 8000])
        shorter = checked_project(tf.instantiate(EXAMPLES[0], {"length": 2000}))
        group = next(clip for clip in shorter.clips if clip.is_group)
        self.assertEqual([k.time_ms for k in group.effects[0].keyframes["opacity"]], [0, 300, 1700, 2000])

    def test_a_repeater_expands_the_prototype_group_for_each_item(self):
        with tempfile.TemporaryDirectory(prefix="cutroom-template-pictures-") as folder:
            picture = _picture(Path(folder) / "step.png")
            items = [{"label": "Record", "picture": str(picture)}, {"label": "Cut"}, {"label": "Publish", "picture": str(picture)}]
            project = checked_project(tf.instantiate(EXAMPLES[1], {"steps": items, "accent": "#00ff00"}))
            groups = sorted((c for c in project.clips if c.is_group), key=lambda c: c.start_ms)
            self.assertEqual(len(groups), 3)
            self.assertEqual([g.start_ms for g in groups], [0, 1200, 2400], "Each item starts spacing_ms later")
            self.assertEqual([g.end_ms for g in groups], [6000] * 3, "Items end with the template")
            self.assertEqual([g.effects[0].params["x"] for g in groups], [0.0, 320.0, 640.0], "and sit offset further")
            labels = [s.graphic.text for s in project.sources if s.name == "Step text"]
            self.assertEqual(sorted(labels), ["Cut", "Publish", "Record"])
            dots = [s.graphic.color for s in project.sources if s.name == "Step dot"]
            self.assertEqual(dots, ["#00ff00"] * 3, "A top-level value reaches every copy")
            pictures = [(s.graphic.text, [c.enabled for c in project.clips if c.source_id == s.id])
                        for s in project.sources if s.name == "Step picture"]
            self.assertEqual(pictures, [(str(picture), [True])] * 2,
                             "A file shows its picture layer; an empty picture leaves the layer out")
            self.assertFalse([s for s in project.sources if s.name == "Logo"], "No logo given: no logo layer")
            from layer_groups import descendants
            self.assertEqual(sorted(len(list(descendants(project, group.id))) for group in groups), [2, 3, 3],
                             "Each copy has the group's layers (the one without a picture is one layer shorter)")
            self.assertEqual(len(project.clips), 2 + 4 + 3 + 4)
        single = checked_project(tf.instantiate(EXAMPLES[1], {"steps": [{"label": "Only"}]}))
        self.assertEqual(sum(1 for c in single.clips if c.is_group), 1)
        self.assertEqual([s.graphic.text for s in single.sources if s.name == "Step text"], ["Only"])
        with self.assertRaisesRegex(TemplateError, "would start after the template ends"):
            tf.instantiate(EXAMPLES[1], {"steps": [{"label": str(n)} for n in range(6)]})
        longer = checked_project(tf.instantiate(EXAMPLES[1], {"steps": [{"label": str(n)} for n in range(6)], "length": 12000}))
        self.assertEqual(sum(1 for c in longer.clips if c.is_group), 6, "A longer duration makes room")
        self.assertEqual(longer.duration_ms, 12000)

    def test_another_aspect_uses_the_variant_or_fits_the_authored_composition(self):
        variant = checked_project(tf.instantiate(EXAMPLES[0], {"name": "Amina"}, "9:16"))
        self.assertEqual((variant.width, variant.height), (1080, 1920))
        self.assertEqual(_layer(variant, "Name").graphic.text, "Amina", "Values apply inside the variant too")
        fitted = checked_project(tf.instantiate(EXAMPLES[1], {}, "9:16"))
        self.assertEqual((fitted.width, fitted.height), (1080, 1920))
        title = _layer(fitted, "Title").graphic
        self.assertAlmostEqual(title.font_size, 64 * 1080 / 1920, places=3,
                               msg="The size value (authored pixels) goes through the fit factor")
        self.assertAlmostEqual(title.y, 96 * 0.5625 + (1920 - 1080 * 0.5625) / 2, places=3, msg="Centred vertically")
        bigger = _layer(checked_project(tf.instantiate(EXAMPLES[1], {"size": 100}, "9:16")), "Title").graphic
        self.assertAlmostEqual(bigger.font_size, 100 * 0.5625, places=3)
        for source in fitted.sources:
            graphic = source.graphic
            if graphic is not None and graphic.kind not in ("null",):
                self.assertTrue(0 <= graphic.x and graphic.x + graphic.width <= 1080 + 1e-6, source.name)
        groups = sorted((c for c in fitted.clips if c.is_group), key=lambda c: c.start_ms)
        self.assertAlmostEqual(groups[1].effects[0].params["x"], 320 * 0.5625, places=3, msg="The offset scales too")
        exact = checked_project(tf.instantiate(EXAMPLES[0], {}, "16:9", size=(1280, 720)))
        self.assertEqual((exact.width, exact.height), (1280, 720))
        with self.assertRaisesRegex(TemplateError, "Unknown aspect"):
            tf.instantiate(EXAMPLES[0], {}, "3:2")
        self.assertEqual(tf.aspect_of(1920, 1080), "16:9")
        self.assertEqual(tf.aspect_of(1080, 1920), "9:16")
        self.assertEqual(tf.aspect_of(1000, 1000), "1:1")
        self.assertEqual(tf.aspect_of(1080, 1350), "4:5")

    def test_the_brand_kit_fills_the_roles_and_the_values_stay_editable(self):
        kit = brand_kit_fixture()
        values = tf.bind_brand_kit(EXAMPLES[0], tf.defaults(EXAMPLES[0]), kit)
        self.assertEqual((values["primary"], values["accent"], values["text_color"]), ("#1f6feb", "#ffd400", "#fafafa"))
        self.assertEqual(values["font"], kit["fonts"]["heading"]["family"])
        self.assertEqual(values["name"], "Your name", "Parameters without a role keep their values")
        steps = tf.bind_brand_kit(EXAMPLES[1], tf.defaults(EXAMPLES[1]), kit)
        self.assertEqual(steps["logo"], kit["logos"]["primary"]["file"])
        explicit = {**values, "accent": "#123456"}
        project = checked_project(tf.instantiate(EXAMPLES[0], explicit))
        self.assertEqual(_layer(project, "Accent").graphic.color, "#123456")
        self.assertEqual(_layer(project, "Card").graphic.color, "#1f6feb")
        record = tf.instance_record(EXAMPLES[0], explicit, "16:9")
        self.assertEqual((record["id"], record["version"], record["aspect"]), (EXAMPLES[0]["id"], 2, "16:9"))
        self.assertEqual(record["values"]["accent"], "#123456")


class RenderAndStoreTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom-template-store-")
        self.root = Path(self.temporary.name)

    def tearDown(self):
        self.temporary.cleanup()

    def test_render_preview_makes_a_picture_with_cutroom_s_renderer(self):
        out = tf.render_preview(EXAMPLES[0], {"name": "Amina", "primary": "#ffffff"}, self.root / "preview.png")
        image = QImage(str(out))
        self.assertEqual((image.width(), image.height()), (480, 270))
        lit = sum(1 for x in range(0, 480, 8) for y in range(0, 270, 6) if QColor(image.pixel(x, y)).lightness() > 40)
        self.assertGreater(lit, 100, "The card and the name are drawn (not a black frame)")
        vertical = tf.render_preview(EXAMPLES[1], {}, self.root / "steps.png", aspect="9:16", at_ms=5000, height=320)
        image = QImage(str(vertical))
        self.assertEqual((image.width(), image.height()), (180, 320))

    def test_a_new_library_is_seeded_with_the_examples_once_and_previews_follow_on_demand(self):
        store = tf.TemplateStore(self.root / "templates")
        self.assertEqual(sorted(store.seed_examples()), sorted(t["id"] for t in EXAMPLES))
        listed = store.list()
        self.assertEqual([item["name"] for item in listed], sorted((t["name"] for t in EXAMPLES), key=str.casefold))
        self.assertEqual([item["preview"] for item in listed], ["", ""], "Seeding writes no preview")
        for example in EXAMPLES:  # The seeded copy is the example, validated and stamped.
            saved = store.get(example["id"])
            self.assertEqual(saved["parameters"], tf.validate(example)["parameters"])
            self.assertTrue(saved["created"])
        self.assertEqual(sorted(store.ensure_previews()), sorted(t["id"] for t in EXAMPLES))
        previews = {item["id"]: item["preview"] for item in store.list()}
        self.assertTrue(all(Path(p).is_file() for p in previews.values()), previews)
        stamps = {ident: Path(path).stat().st_mtime_ns for ident, path in previews.items()}
        self.assertEqual(store.ensure_previews(), [], "Nothing to render the second time")
        self.assertEqual({ident: Path(path).stat().st_mtime_ns for ident, path in previews.items()}, stamps)
        store.delete(EXAMPLES[0]["id"])
        self.assertEqual(store.seed_examples(), [], "Seeded once: a deleted example does not come back")
        self.assertEqual(tf.TemplateStore(self.root / "templates").seed_examples(), [])
        self.assertEqual([item["name"] for item in store.list()], [EXAMPLES[1]["name"]])
        image = QImage(previews[EXAMPLES[1]["id"]])
        self.assertEqual(image.height(), 270)

    def test_the_store_saves_atomically_bundles_assets_and_round_trips_a_zip(self):
        store = TemplateStore(self.root / "templates")
        self.assertEqual(store.list(), [])
        logo = _picture(self.root / "logo.png", colour="#2020d0")
        template = tf.example_template("Numbered steps on a line")
        template["id"] = ""
        template["parameters"][3]["default"] = str(logo)  # An absolute picture: bundled at save.
        ident = store.save(template, assets={"extra.png": _picture(self.root / "extra.png")})
        self.assertRegex(ident, r"^tpl-[0-9a-f]{12}$")
        folder = store.folder(ident)
        self.assertTrue((folder / "template.json").is_file())
        self.assertTrue((folder / "assets" / "logo.png").is_file())
        self.assertTrue((folder / "assets" / "extra.png").is_file())
        self.assertFalse(list(folder.glob(".template.json.*.tmp")), "No temp file is left behind")
        stored = json.loads((folder / "template.json").read_text(encoding="utf-8"))
        self.assertEqual(stored["parameters"][3]["default"], "assets/logo.png")
        self.assertEqual(set(stored["assets"]), {"logo.png", "extra.png"})
        self.assertEqual(len(stored["assets"]["logo.png"]["sha256"]), 64)
        self.assertTrue((folder / "preview.png").is_file(), "A preview is rendered when none is given")
        summaries = store.list()
        self.assertEqual([s["id"] for s in summaries], [ident])
        self.assertEqual(summaries[0]["parameters"][7]["item"][0]["key"], "label")
        self.assertTrue(summaries[0]["preview"].endswith("preview.png"))
        full = store.get(ident)
        self.assertEqual(full["parameters"][3]["default"], str(folder / "assets" / "logo.png"), "Resolved to absolute paths")
        project = checked_project(tf.instantiate(full, {}))
        self.assertEqual(_layer(project, "Logo").graphic.text, str(folder / "assets" / "logo.png"))
        preview = tf.render_preview(full, {}, self.root / "with-logo.png")
        self.assertTrue(preview.is_file(), "The bundled logo renders")
        again = store.save(full)
        self.assertEqual(again, ident, "Saving a resolved template keeps its id and relative asset names")
        self.assertEqual(json.loads((folder / "template.json").read_text(encoding="utf-8"))["parameters"][3]["default"],
                         "assets/logo.png")
        bundle = store.export_zip(ident, self.root / "out" / "steps")
        self.assertEqual(bundle.suffix, ".zip")
        with zipfile.ZipFile(bundle) as archive:
            names = set(archive.namelist())
        self.assertTrue({"template/template.json", "template/assets/logo.png", "template/preview.png", "template/README.txt"} <= names, names)
        other = TemplateStore(self.root / "other")
        imported = other.import_zip(bundle)
        self.assertEqual(imported, ident, "A free id is kept")
        self.assertEqual(other.get(imported)["name"], full["name"])
        self.assertTrue((other.folder(imported) / "assets" / "logo.png").is_file())
        self.assertTrue((other.folder(imported) / "preview.png").is_file())
        second = other.import_zip(bundle)
        self.assertNotEqual(second, imported, "Importing again never overwrites")
        self.assertEqual(other.get(second)["source"], "import")
        store.delete(ident)
        self.assertEqual(store.list(), [])
        with self.assertRaisesRegex(TemplateError, "deleted"):
            store.get(ident)
        self.assertTrue((folder / "assets" / "logo.png").is_file(), "Instances keep the pictures they show")
        with self.assertRaisesRegex(TemplateError, "Unknown template id"):
            store.get("../evil")

    def test_unsafe_oversized_and_broken_zips_are_refused(self):
        store = TemplateStore(self.root / "templates")
        unsafe = self.root / "unsafe.zip"
        with zipfile.ZipFile(unsafe, "w") as archive:
            archive.writestr("template/template.json", json.dumps(EXAMPLES[0]))
            archive.writestr("template/../../evil.txt", "x")
        with self.assertRaisesRegex(TemplateError, "unsafe"):
            store.import_zip(unsafe)
        self.assertFalse((self.root / "evil.txt").exists())
        stray = self.root / "stray.zip"
        with zipfile.ZipFile(stray, "w") as archive:
            archive.writestr("template/template.json", json.dumps(EXAMPLES[0]))
            archive.writestr("template/assets/sub/deep.png", b"x")
        with self.assertRaisesRegex(TemplateError, "unsafe"):
            store.import_zip(stray)
        big = self.root / "big.zip"
        with zipfile.ZipFile(big, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("template/template.json", json.dumps(EXAMPLES[0]))
            archive.writestr("template/assets/huge.png", b"\0" * (tf.MAX_IMAGE_BYTES + 1))
        with self.assertRaisesRegex(TemplateError, "larger"):
            store.import_zip(big)
        incomplete = self.root / "incomplete.zip"
        missing = deepcopy(EXAMPLES[0])
        missing["assets"] = {"gone.png": {"sha256": "0" * 64}}
        with zipfile.ZipFile(incomplete, "w") as archive:
            archive.writestr("template/template.json", json.dumps(missing))
        with self.assertRaisesRegex(TemplateError, "missing"):
            store.import_zip(incomplete)
        self.assertEqual(store.list(), [], "Nothing half-imported stays in the library")
        invalid = self.root / "invalid.zip"
        with zipfile.ZipFile(invalid, "w") as archive:
            archive.writestr("template/template.json", json.dumps({"format": "cutroom-template", "version": 1}))
        with self.assertRaises(TemplateError) as caught:
            store.import_zip(invalid)
        self.assertGreater(len(caught.exception.problems), 3, "Every problem of the file is listed")
        with self.assertRaisesRegex(TemplateError, "readable"):
            store.import_zip(_picture(self.root / "not-a-zip.png"))
        with self.assertRaisesRegex(TemplateError, "does not hold"):
            empty = self.root / "empty.zip"
            with zipfile.ZipFile(empty, "w") as archive:
                archive.writestr("template/README.txt", "nothing")
            store.import_zip(empty)
        with self.assertRaises(TemplateError) as caught:
            store.save({"format": "cutroom-template", "version": 2, "name": "", "composition": {}})
        self.assertGreater(len(caught.exception.problems), 3)
        self.assertEqual(store.list(), [])

    def test_fonts_travel_with_their_licence(self):
        fonts = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
        font = next((fonts / name for name in ("arial.ttf", "segoeui.ttf", "tahoma.ttf") if (fonts / name).is_file()), None)
        if font is None:
            self.skipTest("No system font file to bundle")
        licence = self.root / "LICENCE.txt"
        licence.write_text("Windows system font (test)", encoding="utf-8")
        store = TemplateStore(self.root / "templates")
        ident = store.save(tf.example_template("Lower third"), fonts={"Test Family": (font, licence)}, preview=_picture(self.root / "p.png"))
        folder = store.folder(ident)
        self.assertTrue((folder / "fonts" / font.name).is_file())
        self.assertTrue((folder / "fonts" / "LICENCE.txt").is_file())
        full = store.get(ident)
        self.assertEqual(full["fonts"]["Test Family"]["file"], str(folder / "fonts" / font.name))
        unlicensed = tf.example_template("Lower third")
        unlicensed["fonts"] = {"Family": {"file": "x.ttf"}}
        self.assertTrue(any("licence" in line for line in tf.problems(unlicensed)))


class GraphicRecordTests(unittest.TestCase):
    def test_the_template_record_survives_to_dict_and_older_files_load(self):
        composition = tf.instantiate(EXAMPLES[0], {})
        record = tf.instance_record(EXAMPLES[0], tf.defaults(EXAMPLES[0]), "16:9")
        graphic = Graphic(kind="composition", text="", composition=composition, template=record)
        from dataclasses import asdict
        data = asdict(graphic)
        self.assertEqual(data["template"], record)
        self.assertEqual(graphic_from_dict(data), graphic)
        old = {key: value for key, value in data.items() if key != "template"}
        self.assertIsNone(graphic_from_dict(old).template, "A file written before the field loads unchanged")
        project = Project.new("Older")
        from project import Clip, Source
        project.sources.append(Source("s1", "", "Comp", "Graphic", 5000, True, True, 1920, 1080, 30.0,
                                      graphic=Graphic(kind="composition", text="", composition=composition)))
        project.clips.append(Clip("c1", "s1", "v1", 0, 0, 5000))
        saved = project.to_dict()
        del saved["sources"][0]["graphic"]["template"]
        loaded = Project.from_dict(saved)
        self.assertIsNone(loaded.source("s1").graphic.template)
        with self.assertRaisesRegex(ValueError, "template record"):
            graphic_from_dict({**asdict(Graphic(text="plain")), "template": record})
        with self.assertRaisesRegex(ValueError, "template record"):
            graphic_from_dict({**data, "template": {"values": "bad"}})


class SaveSelectionTests(unittest.TestCase):
    def test_a_composition_declares_its_layers_as_parameters(self):
        """Save Selection as Template (window side, step 11): the core declares the parameters from the layers."""
        from motion_templates import starter_title
        project = Project.new("Edit")
        payload = starter_title(project, "Lower Third")
        template = tf.template_from_composition("My lower third", payload["project"], use_when="A test title.",
                                                tags=["test"])
        keys = [(p["key"], p["kind"]) for p in template["parameters"]]
        self.assertEqual(keys, [("card", "color"), ("editable_text", "text"), ("editable_text_color", "color"),
                                ("editable_text_font", "font"), ("duration", "duration")])
        self.assertEqual(template["parameters"][1]["targets"], [{"layer": "Editable text", "property": "text"}])
        self.assertEqual(template["parameters"][1]["default"], "Your title")
        self.assertEqual(template["parameters"][4]["default"], 3000)
        self.assertEqual((template["aspects"], template["duration_ms"], template["id"]), (["16:9"], 3000, ""))
        self.assertEqual(tf.problems(template), [])
        instance = checked_project(tf.instantiate(template, {"editable_text": "Hello", "card": "#000000", "duration": 4000}))
        self.assertEqual(_layer(instance, "Editable text").graphic.text, "Hello")
        self.assertEqual(_layer(instance, "Card").graphic.color, "#000000")
        self.assertEqual(instance.duration_ms, 4000)
        with tempfile.TemporaryDirectory(prefix="cutroom-template-selection-") as folder:
            store = TemplateStore(Path(folder) / "templates")
            ident = store.save(template, preview=_picture(Path(folder) / "p.png"))
            self.assertEqual(store.get(ident)["name"], "My lower third")
        odd = Project.new("Odd")
        odd.width, odd.height = 1000, 800
        odd_payload = starter_title(odd, "Quote Card")
        fitted = tf.template_from_composition("Odd", odd_payload["project"])
        self.assertEqual(fitted["aspects"], ["1:1"], "1000x800 is nearer to square than to 4:5")
        self.assertEqual((fitted["composition"]["width"], fitted["composition"]["height"]), (1080, 1080))
        self.assertEqual(tf.problems(fitted), [], "An unusual sequence shape is fitted to the nearest aspect")
        twins = deepcopy(payload["project"])
        twins["sources"][0]["name"] = "Editable text"  # Two layers with one name: neither can be a target.
        self.assertEqual([p["key"] for p in tf.template_from_composition("Twins", twins)["parameters"]], ["duration"])


class PromptTests(unittest.TestCase):
    def test_prompt_text_is_short_and_names_each_template(self):
        text = tf.prompt_text(EXAMPLES)
        lines = text.splitlines()
        self.assertEqual(len(lines), 3, "A heading and one line per template")
        for template in EXAMPLES:
            self.assertIn(template["id"], text)
            self.assertIn(template["name"], text)
            self.assertIn(template["use_when"][:40], text)
        self.assertIn("steps (repeater, 1-12 items of label (text), picture (image", text)
        self.assertIn("size (number 24..160)", text)
        self.assertLess(len(text), 1500)
        self.assertEqual(tf.prompt_text([]), "")


class ValuesWidgetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_one_control_per_parameter_and_changes_are_emitted(self):
        from template_panel import RepeaterRows, TemplateValuesWidget, ValueControl
        widget = TemplateValuesWidget(EXAMPLES[1], {"title": "Steps", "steps": [{"label": "A", "picture": ""}]})
        emitted = []
        widget.valuesChanged.connect(emitted.append)
        self.assertEqual(set(widget.controls), {p["key"] for p in EXAMPLES[1]["parameters"]})
        self.assertIsInstance(widget.controls["steps"], RepeaterRows)
        self.assertIsInstance(widget.controls["accent"], ValueControl)
        title = widget.controls["title"]
        self.assertEqual(title.editor.text(), "Steps")
        title.editor.setText("New title")
        title.editor.editingFinished.emit()
        self.assertEqual(emitted[-1]["title"], "New title")
        self.assertEqual(emitted[-1]["steps"], [{"label": "A", "picture": ""}], "The complete values are sent")
        widget.controls["size"].editor.setValue(90)
        self.assertEqual(emitted[-1]["size"], 90)
        self.assertIsInstance(emitted[-1]["size"], int)
        widget.controls["length"].editor.setValue(7.5)
        self.assertEqual(emitted[-1]["length"], 7500)
        rows = widget.controls["steps"]
        self.assertEqual(len(rows._rows), 1)
        self.assertEqual(set(rows._rows[0][1]), {"label", "picture"}, "One control per item parameter")
        rows._add()
        self.assertEqual(len(emitted[-1]["steps"]), 2)
        self.assertEqual(emitted[-1]["steps"][1], {"label": "Step", "picture": ""}, "A new item takes the defaults")
        rows._rows[1][1]["label"].editor.setText("B")
        rows._rows[1][1]["label"].editor.editingFinished.emit()
        self.assertEqual(emitted[-1]["steps"][1]["label"], "B")
        rows._remove(0)
        self.assertEqual(emitted[-1]["steps"], [{"label": "B", "picture": ""}])
        rows._remove(0)
        self.assertEqual(len(emitted[-1]["steps"]), 1, "min_items holds")
        count = len(emitted)
        widget.set_values({"title": "Quiet", "steps": [{"label": "X"}]})
        self.assertEqual(len(emitted), count, "set_values does not emit")
        self.assertEqual(widget.controls["title"].editor.text(), "Quiet")
        self.assertEqual(widget.controls["logo"].editor.text(), "")
        widget.controls["logo"]._commit("C:/pictures/logo.png")
        self.assertEqual(emitted[-1]["logo"], "C:/pictures/logo.png")
        widget.controls["accent"]._commit("#ff0000")
        self.assertEqual(emitted[-1]["accent"], "#ff0000")
        self.assertIn("#ff0000", widget.controls["accent"].editor.styleSheet())


if __name__ == "__main__":
    unittest.main()
