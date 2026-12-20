"""Design tokens (docs/UI_SYSTEM.md): painted colours come from ui_theme.TOKENS by role.

The move of every painter onto the tokens happens file by file. Until it is done this test is a ratchet: no module
may paint MORE raw hex colours than it did on 12 November 2026, and a module that has been moved must stay at zero.
When a file is moved, lower its number here (to 0); the test then keeps it there.
"""

import ast
from pathlib import Path
import re
import unittest

from PySide6.QtGui import QColor

import ui_theme

ROOT = Path(__file__).resolve().parents[1]
RAW = re.compile(r'QColor\(\s*"#[0-9a-fA-F]{6,8}"\s*\)')
# Raw QColor("#...") per module on 12 November 2026 (outside ui_theme, tests and build output). Lower only.
ALLOWED = {
    "build_installer.py": 4, "extensions/asset-hub/panel.py": 1,
}  # Moved to tokens on 12 Nov (0 now): effects_panel, canvas_view, scopes, learn_panel, curve_editor, canvas_tools,
#    then timeline_widget (31, and 33 more in conditions), audio_meter (8) and transcript_panel (1).


def raw_counts() -> dict[str, int]:
    counts = {}
    for path in list(ROOT.glob("*.py")) + list((ROOT / "extensions").rglob("*.py")):
        relative = path.relative_to(ROOT).as_posix()
        if path.name == "ui_theme.py" or "/tests/" in f"/{relative}" or relative.startswith("build/"):
            continue
        found = len(RAW.findall(path.read_text(encoding="utf-8", errors="replace")))
        if found:
            counts[relative] = found
    return counts


def _literals(node):
    """The text constants an expression can give: a constant, or either side of ``a if ... else b``."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        yield node.value
    elif isinstance(node, ast.IfExp):
        yield from _literals(node.body)
        yield from _literals(node.orelse)


def named_tokens() -> dict[str, set[str]]:
    """{token name: the modules that name it} for every theme_color("..."), ui_theme.color("...") and TOKENS["..."]
    in the application's code - also inside ``"a" if ... else "b"``. A painter's typo is found here, without having
    to paint the state that uses it (a drag, a drop, the marquee)."""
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
            names = ()
            if isinstance(node, ast.Call) and node.args:
                function = node.func
                by_alias = isinstance(function, ast.Name) and function.id == "theme_color"
                by_module = (isinstance(function, ast.Attribute) and function.attr == "color"
                             and isinstance(function.value, ast.Name) and function.value.id == "ui_theme")
                if by_alias or by_module:
                    names = tuple(_literals(node.args[0]))
            elif (isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name) and node.value.id == "TOKENS"
                  and module.name != "ui_theme.py"):
                names = tuple(_literals(node.slice))
            for name in names:
                found.setdefault(name, set()).add(relative)
    return found


class UiTokenTests(unittest.TestCase):
    def test_every_token_the_code_names_exists(self):
        named = named_tokens()
        self.assertGreater(len(named), 40, "The scan finds the painters' tokens")
        self.assertIn("drop.invalid_fill", named, "Also a token named only inside 'a if ... else b'")
        unknown = {name: sorted(modules) for name, modules in named.items() if name not in ui_theme.TOKENS}
        self.assertEqual(unknown, {}, "A token that ui_theme.TOKENS does not hold would fail while painting")

    def test_a_see_through_token_keeps_its_colour(self):
        solid, wash = ui_theme.color("drop.valid_fill"), ui_theme.color("drop.valid_fill", 45)
        self.assertEqual((solid.alpha(), wash.alpha()), (255, 45))
        self.assertEqual(wash.rgb(), solid.rgb())
        self.assertEqual(ui_theme.color("accent.line", 0).alpha(), 0, "Zero is an alpha too, not 'no alpha'")

    def test_every_token_is_a_valid_colour_and_unknown_names_fail(self):
        for name in ui_theme.TOKENS:
            self.assertTrue(ui_theme.color(name).isValid(), name)
        self.assertIsInstance(ui_theme.color("playhead"), QColor)
        with self.assertRaises(KeyError):
            ui_theme.color("no.such.token")

    def test_the_tokens_reuse_the_theme_palette_where_they_mean_the_same(self):
        self.assertEqual(ui_theme.TOKENS["accent"], ui_theme.COLORS["accent"])
        self.assertEqual(ui_theme.TOKENS["state.ok"], ui_theme.COLORS["ok"])
        self.assertEqual(ui_theme.TOKENS["text.primary"], ui_theme.COLORS["text"])

    def test_no_module_paints_more_raw_hex_colours_than_before(self):
        counts = raw_counts()
        grown = {name: (found, ALLOWED.get(name, 0)) for name, found in counts.items()
                 if found > ALLOWED.get(name, 0)}
        self.assertEqual(grown, {}, "Use ui_theme.color('<token>') instead of QColor('#...') (docs/UI_SYSTEM.md)")


if __name__ == "__main__":
    unittest.main()
