"""Animated documentary maps (maps.py; plan v2 Phase C "Animated documentary maps"): the bundled Natural Earth file is
checked by its SHA-256; the equirectangular projection puts known cities at the expected pixels (16:9 and 9:16);
a route draws itself (its start is drawn at 25 % of its time, its end only at 100 %) both in the route's own
raster and through the engine; a pin on the route pops in when the route reaches it; an Urdu label is shaped by
Qt like every title; the camera move is a group Transform keyed with the easing preset; map.insert is one undo and
a replaced map too; pins never carry pictures. No network: the bundled file only."""

import math
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QColor, QFontDatabase, QImage
from PySide6.QtWidgets import QApplication

import chart_generator as cg
import command_catalog
import command_layer
from command_fixtures import FIXTURES, fixture_template_store
from composition_data import checked_project
import easing
import fonts
from graphics_renderer import render_graphic, scaled_graphic, text_document
import maps
from media_engine import render_frame
from project import Editor, Project, clone_data
from project_validator import check
from template_format import problems
from ui_command_catalog import UI_COMMANDS

APP = QApplication.instance() or QApplication([])
command_catalog.install_commands()
_FONTS = []


def setUpModule():
    _FONTS.append(fonts.state())


def tearDownModule():
    # An Urdu map's labels are drawn in Noto Nastaliq Urdu, which graphics_renderer registers by itself (fonts.py):
    # Qt's font list goes back as this module found it (the leak guard counts it).
    fonts.restore(_FONTS.pop())


def _fonts() -> bool:
    """The offscreen Windows plugin lists no fonts: read the installed Segoe UI (it has Arabic script)."""
    folder = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
    for name in ("segoeui.ttf", "segoeuib.ttf"):
        if (folder / name).is_file():
            QFontDatabase.addApplicationFont(str(folder / name))
    return "Segoe UI" in QFontDatabase.families()


def _layers(template: dict) -> dict:
    """{layer name: (source, clip)} of a template's composition."""
    project = checked_project(template["composition"])
    clips = {clip.source_id: clip for clip in project.clips}
    return {source.name: (source, clips.get(source.id)) for source in project.sources}


def _is_route(colour: QColor) -> bool:
    return colour.red() > 190 and colour.green() > 140 and colour.blue() < 110 and colour.alpha() > 100


def _route_near(image: QImage, x: float, y: float, reach: int = 2) -> bool:
    """Whether a route-yellow pixel is within ``reach`` pixels of (x, y)."""
    for dx in range(-reach, reach + 1):
        for dy in range(-reach, reach + 1):
            px, py = round(x) + dx, round(y) + dy
            if 0 <= px < image.width() and 0 <= py < image.height() and _is_route(image.pixelColor(px, py)):
                return True
    return False


class DataTests(unittest.TestCase):
    def test_the_bundled_file_is_checked_by_its_sha256(self):
        self.assertEqual(maps.file_digest(maps.DATA_FILE), maps.DATA_SHA256)
        countries = maps.load_countries()
        self.assertEqual(len(countries), 177)
        self.assertEqual(maps.find_country("Saudi Arabia")["code"], "SAU")
        self.assertEqual(maps.find_country("پاکستان")["code"], "PAK", "Found by its Urdu name")
        self.assertEqual(maps.find_country("العراق")["code"], "IRQ", "Found by its Arabic name")
        self.assertEqual(maps.find_country("ind")["name"], "India")
        with self.assertRaisesRegex(ValueError, "No country named"):
            maps.find_country("Atlantis")
        with tempfile.TemporaryDirectory(prefix="cutroom-maps-") as folder:
            data = maps.DATA_FILE.read_bytes()
            changed = Path(folder) / "changed.geojson"
            changed.write_bytes(data.replace(b'"Fiji"', b'"Fuji"', 1))
            with self.assertRaisesRegex(ValueError, "has changed"):
                maps.load_countries(changed)
            crlf = Path(folder) / "crlf.geojson"
            crlf.write_bytes(data.replace(b"\n", b"\r\n"))
            self.assertEqual(len(maps.load_countries(crlf)), 177, "A CRLF checkout of the same file is accepted")
            with self.assertRaisesRegex(ValueError, "could not be read"):
                maps.load_countries(Path(folder) / "missing.geojson")

    def test_the_sharper_1_50m_file_is_checked_by_its_sha256_and_adds_small_countries(self):
        # Question 142 (decision 62): the 1:50m file, downloaded once and bundled, checked like the 1:110m one.
        self.assertEqual(maps.file_digest(maps.DETAIL_FILE), maps.DETAIL_SHA256)
        detail = maps.load_countries(maps.DETAIL_FILE, maps.DETAIL_SHA256)
        self.assertEqual(len(detail), 242)
        self.assertIn("v5.1.2", maps.DETAIL_URL)
        self.assertEqual(maps.find_country("Bahrain")["code"], "BHR", "Not in the 1:110m file; found in the 1:50m one")
        self.assertEqual(maps.find_country("Saudi Arabia")["code"], "SAU")
        with tempfile.TemporaryDirectory(prefix="cutroom-maps-") as folder:
            changed = Path(folder) / "changed-50m.geojson"
            changed.write_bytes(maps.DETAIL_FILE.read_bytes().replace(b'"Fiji"', b'"Fuji"', 1))
            with self.assertRaisesRegex(ValueError, "has changed"):
                maps.load_countries(changed, maps.DETAIL_SHA256)

    def test_small_regions_use_the_1_50m_file_and_wide_ones_the_1_110m(self):
        for region, detail in (("hejaz", True), ("arabia", True), ("middle_east", True), ("south_asia", True),
                               ("muslim_world", False), ("world", False)):
            with self.subTest(region=region):
                self.assertEqual(maps.uses_detail(maps.REGIONS[region]), detail)
        self.assertEqual(maps.map_template(maps.map_spec(region="hejaz"))["generator"]["data"],
                         "Natural Earth 1:50m")
        self.assertEqual(maps.map_template(maps.map_spec(region="world"))["generator"]["data"],
                         "Natural Earth 1:110m")

    def test_a_small_region_shows_many_more_coast_points_than_before(self):
        def points_in_picture(template) -> int:
            project = checked_project(template["composition"])
            count = 0
            for source in project.sources:
                graphic = source.graphic
                words = source.name.split()
                if graphic is None or graphic.kind != "path" or len(words) != 2 or not words[0].isupper():
                    continue  # Country shapes are named "SAU 3"; routes and pins are not.
                for node in graphic.path_points:
                    x, y = graphic.x + node[0] * graphic.width, graphic.y + node[1] * graphic.height
                    count += 0 <= x <= 1920 and 0 <= y <= 1080
            return count
        spec = maps.map_spec(region="hejaz", pins=["Makkah"])
        sharp = points_in_picture(maps.map_template(spec))
        with mock.patch.object(maps, "DETAIL_MAX_SPAN", 0.0):  # The 1:110m file, as before question 142.
            coarse = points_in_picture(maps.map_template(spec))
        self.assertGreater(sharp, 3 * coarse, (sharp, coarse))

    def test_a_ring_is_cut_to_the_picture_and_stays_closed(self):
        square = [(-50, -50), (50, -50), (50, 50), (-50, 50), (-50, -50)]
        cut = maps.clip_ring(square, 0, 0, 100, 100)
        self.assertEqual(sorted(cut), [(0, 0), (0, 50), (50, 0), (50, 50)])
        self.assertEqual(maps.clip_ring([(200, 200), (300, 200), (300, 300)], 0, 0, 100, 100), [], "All outside")
        inside = [(10, 10), (20, 10), (20, 20)]
        self.assertEqual(maps.clip_ring(inside, 0, 0, 100, 100), inside, "All inside: unchanged")

    def test_places_pins_and_route_lines_are_read_in_plain_words(self):
        self.assertEqual(maps.place("Mecca")["key"], "makkah")
        self.assertEqual(maps.place("مدینہ منورہ")["key"], "madinah")
        self.assertIsNone(maps.place("Nowhere"))
        pin = maps.resolve_pin("Madinah", "ur")
        self.assertEqual((pin["label"], pin["holy"]), ("مدینہ منورہ", True))
        self.assertEqual(maps.resolve_pin("Lahore", "ar")["label"], "لاهور")
        self.assertEqual(maps.resolve_pin({"place": "Lahore", "label": "Home"}, "en")["label"], "Home")
        self.assertEqual(maps.parse_pin_line("Ghar-e-Hira; 21.4576; 39.8592"),
                         {"label": "Ghar-e-Hira", "lat": 21.4576, "lon": 39.8592})
        self.assertEqual(maps.parse_pin_line("Makkah"), "Makkah")
        with self.assertRaisesRegex(ValueError, "not a known place"):
            maps.parse_pin_line("Somewhere far")
        self.assertEqual(maps.parse_route_line("Makkah > Madinah -> 24.1, 38.06"), ["Makkah", "Madinah", [24.1, 38.06]])
        with self.assertRaisesRegex(ValueError, "at least two stops"):
            maps.parse_route_line("Makkah")
        with self.assertRaisesRegex(ValueError, "latitude"):
            maps.resolve_pin({"lat": 95, "lon": 10, "label": "x"})

    def test_pins_are_named_points_only_and_holy_places_keep_their_names(self):
        for key in ("image", "icon", "picture"):
            with self.assertRaisesRegex(ValueError, "named points only"):
                maps.resolve_pin({"place": "Makkah", key: "kaaba.png"})
        unnamed = maps.resolve_pin({"lat": 21.4225, "lon": 39.8262}, "ur")
        self.assertEqual((unnamed["label"], unnamed["holy"]), ("مکہ مکرمہ", True), "A holy place is always named")
        template = maps.map_template(maps.map_spec(region="hejaz", pins=["Makkah", "Madinah"]))
        kinds = {source.graphic.kind for source, _clip in _layers(template).values() if source.graphic}
        self.assertNotIn("image", kinds, "No picture is ever placed on a map")
        self.assertLessEqual(kinds, {"rectangle", "path", "ellipse", "text", "null"})


class ProjectionTests(unittest.TestCase):
    def test_known_cities_land_at_expected_pixels(self):
        # Region 30-50 E, 15-35 N: standard parallel 25 N; the region's height fills a 16:9 canvas (54 px a degree).
        for (width, height), expected in (((1920, 1080), {"makkah": (951.49, 733.19), "madinah": (940.97, 568.77),
                                                          "baghdad": (1173.68, 90.98)}),
                                          ((1080, 1920), {"makkah": (530.61, 1173.16), "madinah": (519.0, 991.75),
                                                          "baghdad": (775.77, 464.56)})):
            projection = maps.Projection([30, 15, 50, 35], width, height)
            self.assertEqual(projection.pixel(25, 40), (width / 2, height / 2), "The region's middle is the centre")
            for key, (x, y) in expected.items():
                found = projection.pixel(maps.PLACES[key][0], maps.PLACES[key][1])
                self.assertAlmostEqual(found[0], x, delta=0.05, msg=key)
                self.assertAlmostEqual(found[1], y, delta=0.05, msg=key)
        world = maps.Projection([150, -10, 180, 10], 1920, 1080)
        left, _ = world.pixel(0, 179)
        right, _ = world.pixel(0, -179)
        self.assertGreater(right, left, "Across the 180th meridian a place stays east (no jump across the map)")

    def test_a_pin_on_the_map_is_drawn_at_its_projected_pixel_in_both_shapes(self):
        spec = maps.map_spec(region=[30, 15, 50, 35], pins=["Makkah"])
        for aspect, (x, y) in (("16:9", (951.49, 733.19)), ("9:16", (530.61, 1173.16))):
            template = maps.map_template(spec, aspect=aspect)
            self.assertEqual(problems(template), [], aspect)
            self.assertEqual(template["aspects"], [aspect])
            dot = _layers(template)["Pin 1"][0].graphic
            self.assertAlmostEqual(dot.x + dot.width / 2, x, delta=0.05, msg=aspect)
            self.assertAlmostEqual(dot.y + dot.height / 2, y, delta=0.05, msg=aspect)
            self.assertEqual(template["generator"]["projection"]["kind"], "equirectangular")


class RouteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.spec = maps.map_spec(region="middle_east", pins=["Karachi", "Makkah"], routes=[["Karachi", "Makkah"]],
                                 route_ms=3000)
        cls.template = maps.map_template(cls.spec)
        cls.layers = _layers(cls.template)
        cls.folder = tempfile.mkdtemp(prefix="cutroom-maps-")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.folder, ignore_errors=True)

    def _ends(self):
        graphic = self.layers["Route 1"][0].graphic
        first, last = graphic.path_points[0], graphic.path_points[-1]
        return ((graphic.x + first[0] * graphic.width, graphic.y + first[1] * graphic.height),
                (graphic.x + last[0] * graphic.width, graphic.y + last[1] * graphic.height))

    def test_the_route_follows_the_great_circle_and_its_keys_draw_it_in_order(self):
        source, clip = self.layers["Route 1 draw"]
        keys = source.graphic.path_keyframes
        self.assertEqual(keys[0][0], 0)
        self.assertEqual(keys[-1][0], 3000, "The route is drawn in route_ms")
        self.assertEqual(clip.duration_ms, 3000)
        self.assertEqual(keys[-1][1], source.graphic.path_points, "At the end every node is in its place")
        self.assertTrue(all(node == keys[0][1][0] for node in keys[0][1]), "At the start the line is one point")
        self.assertEqual([k[0] for k in keys], sorted({k[0] for k in keys}), "Keys in time order")
        still = self.layers["Route 1"][1]
        self.assertEqual(still.start_ms, clip.start_ms + 3000, "The still route follows the drawing on its track")
        # The great circle from Karachi to Makkah bends north of the straight line on this projection.
        straight = maps.map_template(maps.map_spec(region="middle_east", routes=[["Karachi", "Makkah"]],
                                                   route_kind="straight"))
        bent = self.layers["Route 1"][0].graphic
        flat = _layers(straight)["Route 1"][0].graphic
        middle_bent = bent.y + bent.path_points[len(bent.path_points) // 2][1] * bent.height
        middle_flat = flat.y + flat.path_points[len(flat.path_points) // 2][1] * flat.height
        self.assertLess(middle_bent, middle_flat - 5, "The great circle runs north of the straight line")

    def test_a_route_draws_itself_start_at_a_quarter_end_only_at_the_end(self):
        graphic = self.layers["Route 1 draw"][0].graphic
        factor = 1 / 6
        (sx, sy), (ex, ey) = self._ends()
        start = (sx * factor, sy * factor)
        end = (ex * factor, ey * factor)
        images = {}
        for share in (0.0, 0.25, 0.75, 1.0):
            path = Path(self.folder) / f"route-{share}.png"
            render_graphic(scaled_graphic(graphic, factor), 320, 180, path, time_ms=3000 * share)
            images[share] = QImage(str(path))
        self.assertFalse(_route_near(images[0.0], *end), "Nothing reaches the end at the start")
        self.assertTrue(_route_near(images[0.25], *start), "The start is drawn at 25 %")
        self.assertFalse(_route_near(images[0.25], *end), "The end is not drawn at 25 %")
        self.assertFalse(_route_near(images[0.75], *end), "The end is not drawn at 75 %")
        self.assertTrue(_route_near(images[1.0], *end), "The end is drawn at 100 %")

        def lit(image):
            return sum(1 for x in range(image.width()) for y in range(image.height())
                       if _is_route(image.pixelColor(x, y)))
        self.assertLess(lit(images[0.25]), lit(images[0.75]))
        self.assertLess(lit(images[0.75]), lit(images[1.0]) + 1)

    def test_the_eased_front_reaches_each_share_of_the_route_at_its_eased_time(self):
        points = [(float(x), 0.0) for x in range(0, 101, 5)]
        curve = easing.preset_curve("Ease In / Out")
        keys, times = maps.draw_keys(points, 2000, curve)
        self.assertEqual(len(keys), len(points))
        middle = times[10]  # Half the length.
        self.assertAlmostEqual(easing.progress(middle / 2000, curve), 0.5, delta=0.01)
        self.assertGreater(times[1] - times[0], times[11] - times[10], "Slow start (more time a step), faster later")

    def test_pins_on_the_route_pop_in_when_the_route_reaches_them(self):
        draw_clip = self.layers["Route 1 draw"][1]
        karachi_pop = self.layers["Pin 1 pop"]
        makkah_pop = self.layers["Pin 2 pop"]
        self.assertEqual(karachi_pop[1].start_ms, draw_clip.start_ms, "The first stop's pin comes with the route")
        self.assertEqual(makkah_pop[1].start_ms, draw_clip.start_ms + 3000, "The last stop's pin when it arrives")
        keys = karachi_pop[0].graphic.path_keyframes
        self.assertEqual(keys[-1][0], maps.POP_MS)
        widths = [max(n[0] for n in nodes) - min(n[0] for n in nodes) for _t, nodes in keys]
        self.assertLess(widths[0], 0.01, "The pin grows from nothing")
        self.assertGreater(max(widths), 1.0, "Back-out: it grows a little past its size")
        self.assertAlmostEqual(widths[-1], 1.0, delta=0.001)
        self.assertEqual(self.layers["Pin 1"][1].start_ms, karachi_pop[1].start_ms + maps.POP_MS)
        label = self.layers["Label 1"][1]
        self.assertEqual(label.start_ms, karachi_pop[1].start_ms + 100)
        self.assertEqual(label.effects[0].kind, "fade")

    def test_the_engine_draws_the_route_over_time(self):
        editor = Editor(Project.new("Tiny"))
        editor.set_sequence_settings(width=320, height=180, fps=30)
        editor = Editor(editor.project)
        editor.template_store = fixture_template_store()
        clip_id = editor.insert_map(region="middle_east", routes=[["Karachi", "Makkah"]], route_ms=3000, start_ms=0)
        inner = checked_project(editor.project.source(editor.project.clip(clip_id).source_id).graphic.composition)
        names = {source.name: source for source in inner.sources}
        draw = next(clip for clip in inner.clips if clip.source_id == names["Route 1 draw"].id)
        route = names["Route 1"].graphic
        first, last = route.path_points[0], route.path_points[-1]
        start = (route.x + first[0] * route.width, route.y + first[1] * route.height)
        end = (route.x + last[0] * route.width, route.y + last[1] * route.height)
        quarter = render_frame(editor.project, draw.start_ms + 750, Path(self.folder) / "quarter.png", overwrite=True)
        done = render_frame(editor.project, draw.start_ms + 3200, Path(self.folder) / "done.png", overwrite=True)
        quarter, done = QImage(str(quarter)), QImage(str(done))
        self.assertTrue(_route_near(quarter, *start, reach=3), "The start is drawn at 25 %")
        self.assertFalse(_route_near(quarter, *end, reach=3), "The end is not drawn at 25 %")
        self.assertTrue(_route_near(done, *end, reach=3), "The end is drawn once the route has arrived")


class LabelTests(unittest.TestCase):
    def test_an_urdu_pin_label_is_shaped_right_to_left_like_every_title(self):
        if not _fonts():
            self.skipTest("Segoe UI is not installed")
        template = maps.map_template(maps.map_spec(region="hejaz", pins=["Madinah"], language="ur"))
        label = _layers(template)["Label 1"][0].graphic
        self.assertEqual(label.text, "مدینہ منورہ", "Kept in reading (logical) order; Qt lays it out right to left")
        self.assertGreater(label.stroke_width, 0, "An outline, so it reads over land and sea")
        self.assertEqual(template["parameters"][0]["key"], "pin_1")
        with tempfile.TemporaryDirectory(prefix="cutroom-maps-") as folder:
            def ink(graphic, name):
                path = render_graphic(graphic, 1920, 1080, Path(folder) / name)
                image = QImage(str(path))
                xs = [x for x in range(int(graphic.x), int(graphic.x + graphic.width))
                      for y in range(int(graphic.y), int(graphic.y + graphic.height), 2)
                      if image.pixelColor(x, y).alpha() > 60]
                return (min(xs), max(xs)) if xs else (0, 0)
            from copy import deepcopy
            shaped = ink(label, "shaped.png")
            broken = deepcopy(label)
            broken.text = "\u200c".join(label.text)  # Zero-width non-joiners: every letter in its isolated form.
            unshaped = ink(broken, "broken.png")
            shaped_width, unshaped_width = shaped[1] - shaped[0], unshaped[1] - unshaped[0]
            self.assertGreater(shaped_width, 0)
            self.assertLess(shaped_width, unshaped_width, "Joined (shaped) letters are narrower than isolated ones")
            document, _top = text_document(label)
            self.assertAlmostEqual(shaped_width, document.idealWidth(),
                                   delta=label.font_size * 0.4 + 2 * label.stroke_width,
                                   msg="The drawn label is graphics_renderer's shaped layout")

    def test_labels_of_close_pins_do_not_overlap(self):
        template = maps.map_template(maps.map_spec(region="hejaz", pins=["Makkah", "Jeddah", "Taif"], language="en"))
        layers = _layers(template)
        boxes = [layers[f"Label {n}"][0].graphic for n in (1, 2, 3)]
        for index, a in enumerate(boxes):
            for b in boxes[index + 1:]:
                apart = (a.x + a.width <= b.x + 0.01 or b.x + b.width <= a.x + 0.01
                         or a.y + a.height <= b.y + 0.01 or b.y + b.height <= a.y + 0.01)
                self.assertTrue(apart, (a.text, b.text))


class CameraTests(unittest.TestCase):
    def test_the_camera_is_a_group_transform_keyed_with_the_easing_preset(self):
        spec = maps.map_spec(region="arabia", pins=["Makkah", "Madinah"], routes=[["Makkah", "Madinah"]],
                             camera_to="route", easing="Ease Out", camera_ms=2000)
        template = maps.map_template(spec)
        project = checked_project(template["composition"])
        group = next(clip for clip in project.clips if clip.is_group)
        self.assertEqual(project.source(group.source_id).name, "Map")
        children = [clip for clip in project.clips if clip.parent_id == group.id]
        self.assertGreater(len(children), 5, "Every country shape is in the camera's group")
        names = {project.source(clip.source_id).name for clip in children}
        self.assertIn("SAU", {name.split()[0] for name in names})
        self.assertFalse(any(name.startswith(("Route", "Pin", "Label")) for name in names),
                         "Routes, pins and labels stay sharp outside the camera")
        transform = group.effects[0]
        self.assertEqual(transform.kind, "transform")
        scale = transform.keyframes["scale"]
        self.assertEqual([k.time_ms for k in scale], [maps.CAMERA_DELAY_MS, maps.CAMERA_DELAY_MS + 2000])
        self.assertEqual(scale[0].curve, easing.preset_curve("Ease Out"))
        self.assertEqual(scale[0].interpolation, "cubic")
        self.assertAlmostEqual(scale[0].value, 1.0, places=3, msg="Starts on the whole region")
        self.assertGreater(scale[1].value, 2.0, "Moves in to the route")
        self.assertLessEqual(scale[1].value, maps.MAX_ZOOM)
        for name in ("anchor_x", "anchor_y", "x", "y"):
            self.assertEqual([k.time_ms for k in transform.keyframes[name]], [k.time_ms for k in scale], name)
        # At the end the framing's centre lands on the canvas centre: X = s * (p - A) + A + x.
        s = scale[1].value
        ax, ay = transform.keyframes["anchor_x"][1].value * 1920, transform.keyframes["anchor_y"][1].value * 1080
        tx, ty = transform.keyframes["x"][1].value, transform.keyframes["y"][1].value
        self.assertAlmostEqual(s * (ax - ax) + ax + tx, 960, delta=0.5)
        self.assertAlmostEqual(s * (ay - ay) + ay + ty, 540, delta=0.5)
        # The route (screen space after the move) sits where the camera puts the map: Makkah's pin at the end.
        projection = maps.Projection(spec["start"], 1920, 1080)
        mx, my = projection.pixel(*maps.PLACES["makkah"][:2])
        pin = _layers(template)["Pin 1"][0].graphic
        self.assertAlmostEqual(s * (mx - ax) + ax + tx, pin.x + pin.width / 2, delta=1.0)
        self.assertAlmostEqual(s * (my - ay) + ay + ty, pin.y + pin.height / 2, delta=1.0)
        self.assertGreaterEqual(_layers(template)["Route 1 draw"][1].start_ms, maps.CAMERA_DELAY_MS + 2000,
                                "The route draws once the camera has settled")

    def test_a_still_camera_has_no_keys_and_the_zoom_is_capped(self):
        still = maps.map_template(maps.map_spec(region="arabia", pins=["Makkah"]))
        group = next(clip for clip in checked_project(still["composition"]).clips if clip.is_group)
        self.assertEqual(group.effects[0].keyframes, {})
        far = maps.map_template(maps.map_spec(region="world", pins=["Makkah"], camera_to="route"))
        self.assertEqual(far["generator"]["zoom"][1], maps.MAX_ZOOM, "The world to one city is capped at 4x")
        with self.assertRaisesRegex(ValueError, "Unknown easing"):
            maps.map_spec(region="world", easing="Wobble")
        with self.assertRaisesRegex(ValueError, "has none"):
            maps.map_spec(region="world", camera_to="route")


class CommandTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.mkdtemp(prefix="cutroom-maps-")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.folder, ignore_errors=True)

    def _editor(self, width=320, height=180) -> Editor:
        editor = Editor(Project.new("Tiny"))
        editor.set_sequence_settings(width=width, height=height, fps=30)
        fresh = Editor(editor.project)
        fresh.template_store = fixture_template_store()
        return fresh

    def test_the_command_is_registered_with_an_example_and_a_menu_entry(self):
        spec = command_layer.get("map.insert")
        self.assertEqual(spec.example["fixture"], "templates")
        self.assertEqual(spec.example["expect"], "change")
        self.assertTrue(spec.goals)
        self.assertIn("map", UI_COMMANDS)
        editor, _refs = FIXTURES["templates"]()
        clip_id = editor.insert_map(**spec.example["args"])
        self.assertEqual(cg.generator_of(editor, clip_id)["kind"], "map")

    def test_insert_is_one_undo_and_a_replaced_map_too(self):
        editor = self._editor()
        before = clone_data(editor.project)
        clip_id = editor.insert_map(region="arabia", highlight=["Saudi Arabia"], pins=["Makkah", "Madinah"],
                                    routes=[["Makkah", "Madinah"]], camera_to="route", title="Hijrah",
                                    start_ms=1000)
        clip = editor.project.clip(clip_id)
        source = editor.project.source(clip.source_id)
        self.assertTrue(source.is_composition)
        self.assertEqual(clip.start_ms, 1000)
        self.assertEqual(len(editor._undo), 1, "One undo")
        self.assertEqual([str(v) for v in check(editor.project)], [])
        record = cg.generator_of(editor, clip_id)
        self.assertEqual(record["kind"], "map")
        editor.set_template_values(clip_id, {"pin_2": "Yathrib"})
        data = maps.map_data(cg.generator_of(editor, clip_id))
        self.assertEqual(data["pins"], ["Makkah", {"place": "Madinah", "label": "Yathrib"}])
        self.assertEqual(data["title"], "Hijrah")
        steps = len(editor._undo)
        new = editor.insert_map(region="hejaz", pins=["Badr"], replace_clip_id=clip_id)
        self.assertEqual(len(editor._undo), steps + 1, "Replace is one undo")
        self.assertEqual(editor.project.clip(new).start_ms, 1000)
        self.assertFalse(any(c.id == clip_id for c in editor.project.clips))
        for _step in range(len(editor._undo)):
            editor.undo()
        self.assertEqual(editor.project, before, "Undo restores the project exactly")
        with self.assertRaisesRegex(ValueError, "at least"):
            editor.insert_map(region="arabia", duration_ms=1000)
        with self.assertRaisesRegex(ValueError, "named points only"):
            editor.insert_map(pins=[{"place": "Makkah", "image": "kaaba.png"}])

    def test_a_vertical_map_is_made_for_9_16_and_the_camera_moves_in_on_the_frame(self):
        editor = self._editor(180, 320)
        clip_id = editor.insert_map(region="arabia", highlight=["Saudi Arabia"], pins=["Makkah", "Madinah"],
                                    routes=[["Makkah", "Madinah"]], camera_to="route", start_ms=0)
        source = editor.project.source(editor.project.clip(clip_id).source_id)
        self.assertEqual(source.graphic.template["aspect"], "9:16")
        inner = checked_project(source.graphic.composition)
        self.assertEqual((inner.width, inner.height), (180, 320))

        def green(path) -> int:
            image = QImage(str(path))
            return sum(1 for x in range(0, image.width(), 3) for y in range(0, image.height(), 3)
                       if (lambda c: c.green() > c.red() + 30 and c.green() > c.blue() + 20)(image.pixelColor(x, y)))
        first = render_frame(editor.project, 0, Path(self.folder) / "v-first.png", overwrite=True)
        last = render_frame(editor.project, maps.CAMERA_DELAY_MS + maps.CAMERA_MS + 100,
                            Path(self.folder) / "v-last.png", overwrite=True)
        self.assertEqual(QImage(str(first)).size().width(), 180)
        self.assertGreater(green(first), 20, "Saudi Arabia is highlighted")
        self.assertGreater(green(last), green(first) * 1.5, "After the move in, the highlighted land fills more")

    def test_the_brand_kit_roles_and_the_values(self):
        template = maps.map_template(maps.map_spec(region="arabia", highlight=["Saudi Arabia", "Yemen"],
                                                   pins=["Makkah"], routes=[["Makkah", "Madinah"]], title="Safar"))
        roles = {p["key"]: p.get("brand_role") for p in template["parameters"]}
        self.assertEqual((roles["sea"], roles["highlight_1"], roles["route"], roles["text_color"]),
                         ("background", "primary", "accent", "text"))
        self.assertIsNone(roles["highlight_2"])
        self.assertEqual(roles["font"], "heading")
        for parameter in template["parameters"]:
            self.assertLessEqual(len(parameter.get("targets", [])), 40, parameter["key"])
        world = maps.map_template(maps.map_spec(region="world"))
        self.assertEqual(problems(world), [])
        self.assertLessEqual(len(world["composition"]["clips"]), maps.MAX_SHAPES + 3)
        light = maps.map_template(maps.map_spec(region="arabia", style="light"))
        self.assertEqual(_layers(light)["Sea"][0].graphic.color, maps.STYLES["light"][0])


if __name__ == "__main__":
    unittest.main()
