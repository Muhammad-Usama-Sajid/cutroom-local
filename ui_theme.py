"""One visual language for Cutroom Local: palette, type scale, spacing, states.

Spacing scale: 4 / 8 / 12 px. Type scale: 9 pt body (Segoe UI with Qt's
automatic Urdu/Arabic fallback), 8 pt captions, 10 pt semibold section titles.
Contrast: body text #e6eaf0 on #20242b (~13:1); secondary #a7b0bd (~7:1);
placeholder/disabled #7f8896 (~4.6:1). Accent #3d8bd9 for focus/selection.
Only presentation is changed here; widgets, data and behaviour are untouched.
"""

from PySide6.QtGui import QColor, QFont, QPalette

COLORS = {
    "window": "#20242b", "panel": "#262b33", "base": "#181b21", "alternate": "#2a3039",
    "button": "#2f3640", "button_hover": "#38414d", "button_pressed": "#262c35",
    "border": "#3a424e", "border_strong": "#4b5563", "text": "#e6eaf0", "muted": "#a7b0bd",
    "placeholder": "#7f8896", "accent": "#3d8bd9", "accent_hover": "#4a98e6",
    "warning": "#f0b45c", "danger": "#ef8b8b", "ok": "#7cc59a",
}

# Semantic tokens for everything a widget PAINTS (docs/UI_SYSTEM.md): a role, never a raw colour, so one change -
# or a light / high-contrast theme later - reaches every painter. Values keep today's dark look.
TOKENS = {
    "surface.sunken": "#15181d", "surface.base": COLORS["base"], "surface.window": COLORS["window"],
    "surface.panel": COLORS["panel"], "surface.raised": COLORS["alternate"], "surface.canvas": "#101318",
    "surface.picture_well": "#050608", "surface.scope": "#0d0f13", "surface.master": "#16191f",
    "surface.master_header": "#232a35", "surface.graph": "#1a2029",
    "line.subtle": "#353c48", "line.default": COLORS["border"], "line.strong": COLORS["border_strong"],
    "text.primary": COLORS["text"], "text.secondary": "#c5ccd8", "text.muted": COLORS["muted"],
    "text.faint": COLORS["placeholder"], "text.on_accent": "#ffffff",
    "accent": COLORS["accent"], "accent.hover": COLORS["accent_hover"], "accent.line": "#70acf0",
    "focus": "#70acf0",
    "playhead": "#f4c36a", "handle": "#f6c56c", "snap": "#7de3cf", "marker": "#d69de8", "marker.label": "#e3b9ef",
    "range.inout": "#2358a8",
    "state.ok": COLORS["ok"], "state.warning": COLORS["warning"], "state.danger": COLORS["danger"],
    "meter.clip": "#ff3b30", "meter.unlit": "#3b2a2c", "meter.well": "#23272e",
    "meter.ok": "#4fc27a", "meter.hot": "#e3c04f", "meter.over": "#e05a4f",   # a bar's zones: to -12, to -3, above
    "text.on_bright": "#15181d",                       # ink on a lit button, a badge or the target tab
    # The timeline (timeline_widget.py): rows, headers, clips by kind, drop targets, the kind-of-sound badges.
    "timeline.row": "#1c2128", "timeline.row_alt": "#20252d", "timeline.header": "#282e38",
    "timeline.header_target": "#2d3541", "timeline.tab": "#323a46", "toggle.locked": "#f4c36a",
    "clip.video": "#365c88", "clip.audio": "#316a62", "clip.graphic": "#775199", "clip.missing": "#743f48",
    "clip.outline": "#7087a0", "clip.selected": "#f4c36a", "clip.trim": "#a8bed5", "clip.trim_selected": "#f9d68f",
    "drop.valid": "#82e0c2", "drop.invalid": "#ff899c", "keyframe.volume": "#ffd166",
    # Washes, always painted see-through (color(token, alpha)): the row under a proposed drop, a dragged clip's
    # ghost, the In / Out range in the ruler, a selected gap, a clip's waveform.
    "drop.valid_row": "#387a67", "drop.invalid_row": "#a23945", "drop.valid_fill": "#64d2b9",
    "drop.invalid_fill": "#e65569", "range.ruler": "#50a0dc", "gap.fill": "#58a6ff", "clip.waveform": "#96dcc8",
    "sound.dialogue": "#5aa9e6", "sound.music": "#c58af0", "sound.effects": "#f0a35c", "sound.ambience": "#7cc59a",
    # A marker's colour (project.MARKER_COLORS): its flag and line, and its range as a wash over the ruler.
    "marker.purple": "#d69de8", "marker.red": "#ef6b6b", "marker.orange": "#f0a35c", "marker.yellow": "#e8cf5a",
    "marker.green": "#6fcf8a", "marker.cyan": "#5fd3e0", "marker.blue": "#6aa8f0", "marker.pink": "#f38ac0",
}


def color(token: str, alpha: int | None = None) -> QColor:
    """The QColor of a semantic token ("timeline" painters and friends): KeyError for an unknown name, so a typo
    fails in tests instead of painting black. ``alpha`` (0-255) makes it see-through, for a wash over what is
    already painted (a drop target, a selected gap, the marquee)."""
    colour = QColor(TOKENS[token])
    if alpha is not None:
        colour.setAlpha(alpha)
    return colour


STYLESHEET = """
QWidget {{ color: {text}; }}
QMainWindow, QDialog {{ background: {window}; }}
QToolTip {{ background: #303844; color: #ffffff; border: 1px solid {border_strong}; padding: 4px 8px; }}
QMenuBar {{ background: {window}; padding: 2px 4px; }}
QMenuBar::item {{ padding: 4px 8px; border-radius: 4px; }}
QMenuBar::item:selected {{ background: {button_hover}; }}
QMenu {{ background: {panel}; border: 1px solid {border}; padding: 4px; }}
QMenu::item {{ padding: 5px 24px 5px 12px; border-radius: 4px; }}
QMenu::item:selected {{ background: {accent}; color: #ffffff; }}
QMenu::item:disabled {{ color: {placeholder}; }}
QMenu::separator {{ height: 1px; background: {border}; margin: 4px 8px; }}
QToolBar {{ background: {window}; border: none; border-bottom: 1px solid {border}; spacing: 4px; padding: 4px 8px; }}
QToolBar QToolButton {{ padding: 4px 10px; border-radius: 4px; }}
QToolBar QToolButton:hover {{ background: {button_hover}; }}
QToolBar QToolButton:pressed {{ background: {button_pressed}; }}
QToolBar QToolButton:disabled {{ color: {placeholder}; }}
QStatusBar {{ background: {window}; border-top: 1px solid {border}; }}
QStatusBar QLabel {{ color: {muted}; padding: 0 4px; }}
QPushButton {{ background: {button}; border: 1px solid {border}; border-radius: 4px; padding: 4px 10px; min-height: 18px; }}
QPushButton:hover {{ background: {button_hover}; border-color: {border_strong}; }}
QPushButton:pressed {{ background: {button_pressed}; }}
QPushButton:focus {{ border-color: {accent}; }}
QPushButton:disabled {{ color: {placeholder}; background: {window}; border-color: {button}; }}
QPushButton[primary="true"] {{ background: {accent}; border-color: {accent}; color: #ffffff; font-weight: 600; }}
QPushButton[primary="true"]:hover {{ background: {accent_hover}; }}
QPushButton[primary="true"]:disabled {{ background: {button}; border-color: {button}; color: {placeholder}; }}
QLineEdit, QComboBox, QTextEdit, QPlainTextEdit {{
    background: {base}; border: 1px solid {border}; border-radius: 4px; padding: 3px 6px;
    selection-background-color: {accent}; }}
/* Dropdown lists open BELOW their box, as on Windows. Fusion with a stylesheet opened them on
   top of the box with the current item under the mouse, so the release of a slightly long or
   drifting click landed on that item, picked it and closed the list at once - the owner's
   "dropdowns close by themselves" (2026-11-06). */
QComboBox {{ combobox-popup: 0; }}
QLineEdit:focus, QComboBox:focus, QTextEdit:focus {{ border-color: {accent}; }}
QLineEdit:disabled, QComboBox:disabled {{ color: {placeholder}; background: {window}; }}
/* Spin boxes keep native Fusion arrows (palette-coloured); a border/padding
   rule here would drop the arrow sub-controls. */
QComboBox QAbstractItemView {{ background: {panel}; border: 1px solid {border}; selection-background-color: {accent}; }}
QCheckBox {{ spacing: 6px; }}
QCheckBox::indicator {{ width: 14px; height: 14px; border: 1px solid {border_strong}; border-radius: 3px; background: {base}; }}
QCheckBox::indicator:hover {{ border-color: {accent}; }}
QCheckBox::indicator:checked {{ background: {accent}; border-color: {accent}; }}
QCheckBox:disabled {{ color: {placeholder}; }}
QTabWidget::pane {{ border: 1px solid {border}; border-radius: 4px; top: -1px; background: {panel}; }}
QTabBar::tab {{ background: {window}; border: 1px solid {border}; border-bottom: none; padding: 5px 12px;
    border-top-left-radius: 4px; border-top-right-radius: 4px; color: {muted}; margin-right: 2px; }}
QTabBar::tab:selected {{ background: {panel}; color: {text}; }}
QTabBar::tab:hover {{ color: {text}; }}
QTableWidget, QListWidget, QTreeWidget {{ background: {base}; alternate-background-color: {alternate};
    border: 1px solid {border}; border-radius: 4px; gridline-color: {border}; }}
QHeaderView::section {{ background: {panel}; color: {muted}; border: none; border-bottom: 1px solid {border}; padding: 4px 6px; }}
/* Docked panels (workspaces.py): a title strip per panel, separators to drag between panels. */
QDockWidget {{ color: {text}; }}
QDockWidget::title {{ background: {panel}; padding: 4px 8px; border-bottom: 1px solid {border}; }}
QMainWindow::separator {{ background: {window}; width: 5px; height: 5px; }}
QMainWindow::separator:hover {{ background: {accent}; }}
/* The workspace row (Editing, Color, ...): flat words, the current one underlined, as in Premiere. */
QTabBar#WorkspaceTabs::tab {{ background: transparent; border: none; border-bottom: 2px solid transparent;
    padding: 4px 12px; margin-right: 2px; color: {muted}; }}
QTabBar#WorkspaceTabs::tab:selected {{ color: {text}; border-bottom: 2px solid {accent}; }}
QTabBar#WorkspaceTabs::tab:hover {{ color: {text}; }}
QSplitter::handle {{ background: {window}; }}
QSplitter::handle:hover {{ background: {accent}; }}
QSplitter::handle:horizontal {{ width: 5px; }}
QSplitter::handle:vertical {{ height: 5px; }}
QProgressBar {{ background: {base}; border: 1px solid {border}; border-radius: 4px; text-align: center; height: 14px; }}
QProgressBar::chunk {{ background: {accent}; border-radius: 3px; }}
QScrollBar:vertical {{ background: {window}; width: 10px; margin: 0; }}
QScrollBar:horizontal {{ background: {window}; height: 10px; margin: 0; }}
QScrollBar::handle {{ background: {border_strong}; border-radius: 4px; min-height: 24px; min-width: 24px; }}
QScrollBar::handle:hover {{ background: #5d6878; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QSlider::groove:horizontal {{ height: 4px; background: {border}; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {accent}; border-radius: 2px; }}
QSlider::handle:horizontal {{ background: {text}; width: 12px; height: 12px; margin: -5px 0; border-radius: 6px; }}
QSlider::handle:horizontal:disabled {{ background: {placeholder}; }}
QLabel[role="section"] {{ font-size: 10pt; font-weight: 600; color: {text}; }}
QLabel[role="caption"] {{ font-size: 8pt; color: {muted}; }}
QLabel[role="hint"] {{ color: {muted}; }}
/* The small kit (ui_kit.py): a chip is a rounded switch, an icon button a flat square that lights up when on. */
QToolButton[role="chip"] {{ background: {base}; border: 1px solid {border}; border-radius: 10px; padding: 2px 10px; }}
QToolButton[role="chip"]:hover {{ border-color: {border_strong}; }}
QToolButton[role="chip"]:checked {{ background: {accent}; border-color: {accent}; color: #ffffff; }}
QToolButton[role="chip"]:disabled {{ color: {placeholder}; }}
QToolButton[role="icon"] {{ background: transparent; border: none; border-radius: 4px; padding: 3px; }}
QToolButton[role="icon"]:hover {{ background: {button_hover}; }}
QToolButton[role="icon"]:pressed {{ background: {button_pressed}; }}
QToolButton[role="icon"]:checked {{ background: {accent}; }}
QToolButton[role="icon"]:disabled {{ background: transparent; }}
QLabel#ViewerMode {{ font-weight: 700; color: {accent}; padding: 1px 6px; border: 1px solid {accent}; border-radius: 3px; }}
""".format(**COLORS)


def build_palette():
    palette = QPalette()
    roles = QPalette.ColorRole
    for role, key in ((roles.Window, "window"), (roles.WindowText, "text"), (roles.Base, "base"),
                      (roles.AlternateBase, "alternate"), (roles.Text, "text"), (roles.Button, "button"),
                      (roles.ButtonText, "text"), (roles.Highlight, "accent"), (roles.ToolTipBase, "panel"),
                      (roles.ToolTipText, "text"), (roles.PlaceholderText, "placeholder"), (roles.Link, "accent"),
                      (roles.Light, "border_strong"), (roles.Midlight, "border"), (roles.Mid, "button"),
                      (roles.Dark, "base"), (roles.Shadow, "base")):
        palette.setColor(role, QColor(COLORS[key]))
    palette.setColor(roles.HighlightedText, QColor("#ffffff"))
    palette.setColor(roles.BrightText, QColor("#ffffff"))
    for role in (roles.Text, roles.ButtonText, roles.WindowText):
        palette.setColor(QPalette.ColorGroup.Disabled, role, QColor(COLORS["placeholder"]))
    return palette


def apply_theme(app):
    app.setStyle("Fusion")
    app.setFont(QFont("Segoe UI", 9))
    app.setPalette(build_palette())
    app.setStyleSheet(STYLESHEET)
    import combo_guard
    combo_guard.install(app)  # The click that opens a dropdown never closes it.
