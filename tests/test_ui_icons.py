"""Icons (ui_icons.py, docs/UI_SYSTEM.md): Lucide drawings tinted from the design tokens.

The files in resources/icons are the ones the manifest names, unchanged (SHA-256), plain drawings with nothing
that could run or load anything; a picture has the token's colour and the asked size at every screen scale; a QIcon
has its disabled and its checked picture; an unknown name fails; and every icon the application's code names exists.
"""

import ast
import hashlib
import os
from pathlib import Path
import unittest
import xml.etree.ElementTree as ET

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSize
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

import ui_icons
import ui_theme

ROOT = Path(__file__).resolve().parents[1]
ELEMENTS = {"svg", "path", "circle", "rect", "line", "polyline", "polygon", "ellipse"}


def colours(pixmap) -> dict[str, int]:
    """{colour name: pixels} of the pixels that are fully opaque."""
    image = pixmap.toImage()
    found: dict[str, int] = {}
    for y in range(image.height()):
        for x in range(image.width()):
            pixel = image.pixelColor(x, y)
            if pixel.alpha() == 255:
                found[pixel.name()] = found.get(pixel.name(), 0) + 1
    return found


def named_icons() -> dict[str, set[str]]:
    """{icon name: modules} for every ui_icons.icon("..."), ui_icons.pixmap("...") and IconButton("...") in the
    application's code, also inside ``"a" if ... else "b"``."""
    def literals(node):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            yield node.value
        elif isinstance(node, ast.IfExp):
            yield from literals(node.body)
            yield from literals(node.orelse)

    found: dict[str, set[str]] = {}
    for module in list(ROOT.glob("*.py")) + list((ROOT / "extensions").rglob("*.py")):
        relative = module.relative_to(ROOT).as_posix()
        if "/tests/" in f"/{relative}" or relative.startswith("build/"):
            continue
        try:
            tree = ast.parse(module.read_text(encoding="utf-8", errors="replace"))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and node.args):
                continue
            function = node.func
            from_module = (isinstance(function, ast.Attribute) and function.attr in ("icon", "pixmap")
                           and isinstance(function.value, ast.Name) and function.value.id == "ui_icons")
            a_button = isinstance(function, ast.Name) and function.id == "IconButton"
            if from_module or a_button:
                for name in literals(node.args[0]):
                    found.setdefault(name, set()).add(relative)
    return found


class UiIconTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_the_files_are_the_manifests_unchanged_and_plain_drawings(self):
        manifest = ui_icons.manifest()
        self.assertEqual((manifest["name"], manifest["licence"]), ("Lucide", "ISC"))
        self.assertEqual(len(manifest["commit"]), 40, "Pinned to one commit, not a moving branch")
        files = {path.stem for path in ui_icons.ICON_DIR.glob("*.svg")}
        self.assertEqual(files, set(manifest["files"]), "No file without a manifest line, no line without a file")
        self.assertGreaterEqual(len(files), 150)
        licence = (ui_icons.ICON_DIR / manifest["licence_file"]).read_bytes().replace(b"\r\n", b"\n")
        self.assertEqual(hashlib.sha256(licence).hexdigest(), manifest["licence_sha256"])
        self.assertIn(b"ISC License", licence)
        self.assertIn(b"Cole Bemis", licence, "The notice for the drawings that come from Feather (MIT) is kept")
        for name, digest in manifest["files"].items():
            data = (ui_icons.ICON_DIR / f"{name}.svg").read_bytes().replace(b"\r\n", b"\n")
            self.assertEqual(hashlib.sha256(data).hexdigest(), digest, name)
            text = data.decode("utf-8")
            self.assertNotIn("<!", text, name)   # No document type, entity or comment.
            self.assertNotIn("<?", text, name)
            root = ET.fromstring(text)
            for element in root.iter():
                self.assertIn(element.tag.split("}")[-1], ELEMENTS, name)
                for attribute in element.attrib:
                    self.assertFalse(attribute.lower().startswith("on") or "href" in attribute.lower()
                                     or attribute == "style", f"{name}: {attribute}")
            self.assertEqual(root.attrib.get("stroke"), "currentColor", name)

    def test_a_picture_has_the_tokens_colour_and_the_asked_size_at_every_scale(self):
        accent = ui_theme.color("accent").name()
        picture = ui_icons.pixmap("scissors", "accent", 20)
        self.assertEqual((picture.width(), picture.height(), picture.devicePixelRatio()), (20, 20, 1.0))
        found = colours(picture)
        self.assertTrue(found, "Something is drawn")
        self.assertEqual(set(found), {accent}, "Every solid pixel is the token's colour")
        self.assertEqual(picture.toImage().pixelColor(0, 0).alpha(), 0, "The corner stays see-through")
        double = ui_icons.pixmap("scissors", "accent", 20, scale=2.0)
        self.assertEqual((double.width(), double.height(), double.devicePixelRatio()), (40, 40, 2.0))
        self.assertGreater(sum(colours(double).values()), sum(found.values()), "More pixels, not a stretched copy")
        self.assertIs(ui_icons.pixmap("scissors", "accent", 20), picture, "Rendered once")

    def test_an_icon_has_its_disabled_and_its_checked_picture(self):
        icon = ui_icons.icon("lock", token="toggle.locked")
        self.assertFalse(icon.isNull())
        size = QSize(16, 16)
        normal = colours(icon.pixmap(size, 1.0, QIcon.Mode.Normal, QIcon.State.Off))
        disabled = colours(icon.pixmap(size, 1.0, QIcon.Mode.Disabled, QIcon.State.Off))
        checked = colours(icon.pixmap(size, 1.0, QIcon.Mode.Normal, QIcon.State.On))
        self.assertEqual(set(normal), {ui_theme.color("toggle.locked").name()})
        self.assertEqual(set(disabled), {ui_theme.color("text.faint").name()})
        self.assertEqual(set(checked), {ui_theme.color("text.on_accent").name()})
        sharp = icon.pixmap(size, 2.0, QIcon.Mode.Normal, QIcon.State.Off)
        self.assertEqual((sharp.width(), sharp.devicePixelRatio()), (32, 2.0), "A sharp picture on a 200 % screen")

    def test_an_unknown_name_or_token_fails(self):
        with self.assertRaises(KeyError):
            ui_icons.icon("no-such-icon")
        with self.assertRaises(KeyError):
            ui_icons.pixmap("play", "no.such.token")
        self.assertIn("play", ui_icons.names())
        self.assertEqual(ui_icons.names(), sorted(ui_icons.names()))

    def test_every_icon_the_code_names_exists(self):
        named = named_icons()
        known = set(ui_icons.names())
        unknown = {name: sorted(modules) for name, modules in named.items() if name not in known}
        self.assertEqual(unknown, {}, "An icon the code names must be in resources/icons (see ui_icons.names())")

    def test_the_default_size_is_a_16_pixel_square(self):
        self.assertEqual(ui_icons.icon_size(), QSize(16, 16))
        self.assertEqual(ui_icons.icon_size(20), QSize(20, 20))
        picture = ui_icons.pixmap("play")
        self.assertEqual((picture.width(), picture.height()), (16, 16))
        self.assertEqual(set(colours(picture)), {ui_theme.color("text.secondary").name()}, "The default colour")


if __name__ == "__main__":
    unittest.main()
