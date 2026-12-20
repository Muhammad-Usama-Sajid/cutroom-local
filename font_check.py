"""Missing-font detection and replacement for editable text layers.

Fonts are matched by family name (case-insensitive) against the fonts Qt can
see on this PC. Text layers inside nested compositions are included. A
replacement changes only the font family, in one undoable Editor change.
"""

from __future__ import annotations


def installed_families() -> set[str]:
    from PySide6.QtGui import QFontDatabase
    return {family.casefold() for family in QFontDatabase.families()}


def _text_layers(project_dict):
    """Yield graphic dicts of text layers, including nested compositions."""
    for source in project_dict.get("sources", []):
        graphic = source.get("graphic") or {}
        if graphic.get("kind") == "text":
            yield source.get("name", "Text"), graphic
        if graphic.get("kind") == "composition" and isinstance(graphic.get("composition"), dict):
            yield from _text_layers(graphic["composition"])


def missing_fonts(project, installed=None) -> dict[str, list[str]]:
    """{font family: [layer names]} for families not installed here."""
    installed = installed_families() if installed is None else {f.casefold() for f in installed}
    missing: dict[str, list[str]] = {}
    for name, graphic in _text_layers(project.to_dict()):
        family = graphic.get("font_family", "")
        if family and family.casefold() not in installed:
            missing.setdefault(family, []).append(name)
    return missing


def replace_font(project, old_family: str, new_family: str) -> int:
    """Replace a font family everywhere (used inside Editor._change). Returns layers changed."""
    if not isinstance(new_family, str) or not new_family.strip() or len(new_family) > 200:
        raise ValueError("Choose a replacement font.")
    changed = 0

    def visit(target):
        nonlocal changed
        for source in target.sources:
            graphic = source.graphic
            if graphic is None:
                continue
            if graphic.kind == "text" and graphic.font_family.casefold() == old_family.casefold():
                graphic.font_family = new_family.strip()
                changed += 1
            elif graphic.kind == "composition" and isinstance(graphic.composition, dict):
                from project import Project
                child = Project.from_dict(graphic.composition)
                visit(child)
                graphic.composition = child.to_dict()
    visit(project)
    if not changed:
        raise ValueError(f"No text layer uses '{old_family}'.")
    return changed
