"""Icons (docs/UI_SYSTEM.md): Lucide drawings, tinted from the design tokens like text.

The drawings are the SVG files in resources/icons, unchanged from Lucide 1.61.0 (ISC licence: resources/icons/LICENSE;
the release, its commit and every file's SHA-256 are in resources/icons/icons.json). Each is drawn with one stroke
colour, "currentColor"; that word is replaced by a token's colour before Qt renders the drawing, so an icon follows
the theme - and a light or high-contrast theme later - without a second set of files.

    icon("scissors")                       a QIcon for a button or an action: text.secondary, text.faint when
                                           disabled, text.on_accent when the button is checked (lit)
    icon("lock", token="toggle.locked")    another colour for the normal state
    pixmap("scissors", "accent", 20)       one picture, 20 logical pixels, for a painter
    names()                                every icon there is

An unknown name is a KeyError: a typo fails in the tests (tests/test_ui_icons.py also scans the code for every
icon("...") it names) instead of leaving an empty button. Pictures are cached per name, colour, size and screen
scale; nothing is read from disk twice.
"""

from __future__ import annotations

from functools import lru_cache
import json
from pathlib import Path
import sys

from PySide6.QtCore import QByteArray, QRectF, QSize, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

from ui_theme import TOKENS

ICON_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent)) / "resources" / "icons"
DEFAULT_SIZE = 16
SCALES = (1.0, 1.25, 1.5, 2.0)   # The screen scales a QIcon is prepared for (Windows 100 %, 125 %, 150 %, 200 %).


@lru_cache(maxsize=1)
def manifest() -> dict:
    """resources/icons/icons.json: where the drawings came from and each file's SHA-256."""
    return json.loads((ICON_DIR / "icons.json").read_text(encoding="utf-8"))


def names() -> list[str]:
    return sorted(manifest()["files"])


@lru_cache(maxsize=None)
def _drawing(name: str) -> str:
    if name not in manifest()["files"]:
        raise KeyError(f"No icon named {name!r} (see ui_icons.names())")
    return (ICON_DIR / f"{name}.svg").read_text(encoding="utf-8")


@lru_cache(maxsize=4096)
def _render(name: str, colour: str, size: int, scale_percent: int) -> QPixmap:
    pixels = max(1, round(size * scale_percent / 100))
    picture = QPixmap(pixels, pixels)
    picture.fill(Qt.GlobalColor.transparent)
    renderer = QSvgRenderer(QByteArray(_drawing(name).replace("currentColor", colour).encode("utf-8")))
    painter = QPainter(picture)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    renderer.render(painter, QRectF(0, 0, pixels, pixels))
    painter.end()
    picture.setDevicePixelRatio(scale_percent / 100)
    return picture


def pixmap(name: str, token: str = "text.secondary", size: int = DEFAULT_SIZE, scale: float = 1.0) -> QPixmap:
    """The icon as one picture of ``size`` logical pixels in the colour of ``token``, for a screen scale."""
    return _render(name, TOKENS[token], int(size), round(scale * 100))


def icon(name: str, token: str = "text.secondary", size: int = DEFAULT_SIZE, *, on_token: str = "text.on_accent",
         disabled_token: str = "text.faint") -> QIcon:
    """A QIcon with its normal, disabled and checked pictures at every screen scale. ``on_token`` colours the
    checked (lit) state of a checkable button, whose background is the accent colour."""
    result = QIcon()
    for scale in SCALES:
        percent = round(scale * 100)
        normal = _render(name, TOKENS[token], int(size), percent)
        result.addPixmap(normal, QIcon.Mode.Normal, QIcon.State.Off)
        result.addPixmap(normal, QIcon.Mode.Active, QIcon.State.Off)
        result.addPixmap(_render(name, TOKENS[disabled_token], int(size), percent), QIcon.Mode.Disabled,
                         QIcon.State.Off)
        lit = _render(name, TOKENS[on_token], int(size), percent)
        for mode in (QIcon.Mode.Normal, QIcon.Mode.Active, QIcon.Mode.Selected):
            result.addPixmap(lit, mode, QIcon.State.On)
        result.addPixmap(_render(name, TOKENS[disabled_token], int(size), percent), QIcon.Mode.Disabled,
                         QIcon.State.On)
    return result


def icon_size(size: int = DEFAULT_SIZE) -> QSize:
    return QSize(int(size), int(size))


__all__ = ["DEFAULT_SIZE", "ICON_DIR", "icon", "icon_size", "manifest", "names", "pixmap"]
