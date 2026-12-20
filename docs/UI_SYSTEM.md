# Cutroom Local - the UI system (design tokens, spacing, the small kit)

Plan version 2, Phase A, "interface foundations" (11 November 2026 research R6 items 3-5; UI_GAP rows 7, 11, 12, 13
need it). Written 12 November 2026. Status the same day: **steps 1 and 2 of the order below are built** - the
tokens, `ui_theme.color(name, alpha)`, the two tests, and every core painter moved (effects_panel, canvas_view,
scopes, learn_panel, curve_editor, canvas_tools, then timeline_widget with its 64 colours, audio_meter and
transcript_panel), main_window's last three the same day. Left: the installer script's drawing of its own icon
(4) and one colour in the Asset Hub extension. **Steps 3 and 4 are built too** (12 November, later): the kit
(ui_kit.py), the icons (ui_icons.py, resources/icons) and the Templates panel as a thumbnail grid (library_panels.py);
the grid's hover previews, drag to the timeline and Brand Kit colours are still to come.

## Why

`ui_theme.COLORS` (17 colours) styles the widgets through the stylesheet, but every painted widget (the timeline,
the monitor's canvas, the meters, the scopes, the curve editor, the Learn chart) picks its own hex colours: 95
`QColor("#...")` in 25 files, 30 of them in `timeline_widget.py`. There are two palettes in parallel. The timeline's
greys are `#191c22` / `#252a33` against the theme's `#181b21` / `#262b33`, and its confidence colours `#3fb950` /
`#d29922` / `#f85149` sit against the theme's ok / warning / danger. A colour change, a light theme or a high-contrast
theme is impossible without touching every painter.

## The rule

Every colour a widget paints comes from a **semantic token** in `ui_theme`: `ui_theme.color("timeline.ruler")`
returns a `QColor`; `ui_theme.color("drop.valid_fill", 45)` returns it see-through, for a wash over what is already
painted. No module except `ui_theme.py` writes a hex colour. The only exceptions are colours that are **data**, such
as a clip label colour, a Brand Kit colour or a colour the user picked. Two tests enforce the rule
(tests/test_ui_tokens.py): a ratchet that counts `QColor("#` per module (a moved module stays at zero), and a scan
of the code for every token it names - `theme_color("...")`, `ui_theme.color("...")`, `TOKENS["..."]`, also inside
`"a" if ... else "b"` - so a painter's typo fails in the test instead of while painting a drag or a drop.

## Tokens (dark theme values; each name is a role, not a colour)

| Group | Token | Value | Used by (today's hex) |
| --- | --- | --- | --- |
| Surfaces | `surface.sunken` | #15181d | meters, effects graph, effect list background (#15181d) |
| | `surface.base` | #181b21 | text fields, Learn chart, timeline body (#191c22, #181b21) |
| | `surface.window` | #20242b | window, dialogs |
| | `surface.panel` | #262b33 | panels, the ruler (#252a33) |
| | `surface.raised` | #2a3039 | alternating rows, inactive header buttons (#2a3039, #2a2f37) |
| | `surface.canvas` | #101318 | the monitor's area around the picture (#101318) |
| | `surface.scope` | #0d0f13 | scopes (#0d0f13) |
| | `surface.master` | #16191f / header #232a35 | the timeline's Master row |
| Lines | `line.subtle` | #353c48 | ruler ticks, grid lines (#353c48, #303742, #3a404a) |
| | `line.default` | #3a424e | borders, scope graticule (#3a424e, #414956) |
| | `line.strong` | #4b5563 | strong borders, meter ticks (#4b5563, #4c5563) |
| Text | `text.primary` | #e6eaf0 | (#e6eaf0, #edf1f6, #f5f6fa, #ffffff on dark) |
| | `text.secondary` | #c5ccd8 | ruler numbers, headers (#c5ccd8, #c0c8d5, #c6d0dc, #d3dde9) |
| | `text.muted` | #a7b0bd | hints, axes (#a7b0bd, #aab4c4, #aeb9c9, #9cacc0, #9ba7b8) |
| | `text.faint` | #7f8896 | placeholders, disabled (#7f8896, #8d99ab, #596778) |
| | `text.on_accent` | #ffffff | text on accent buttons and the selection |
| Accent | `accent` | #3d8bd9 | primary buttons, the Learn bars (#3d8bd9, #397ec4) |
| | `accent.hover` | #4a98e6 | |
| | `accent.line` | #70acf0 | selection outlines, the insert line (#70acf0, #70bbef, #58a6ff, #6abcf5) |
| | `focus` | #70acf0 | keyboard focus ring |
| Editing | `playhead` | #f4c36a | the playhead (#f4c36a, #f3c46a) |
| | `handle` | #f6c56c | the monitor's handles, the keyframe diamond (#f6c56c, #ffd080) |
| | `snap` | #7de3cf | the snap guide |
| | `marker` | #d69de8 / label #e3b9ef | markers |
| | `range.inout` | #2358a8 / #2040a0 | the In / Out range shading |
| States | `state.ok` | #7cc59a | confidence high, success (#3fb950, #00aa00) |
| | `state.warning` | #f0b45c | confidence medium (#d29922, #ff8800) |
| | `state.danger` | #ef8b8b | confidence low, errors (#f85149, #ff0000, #ef8b8b) |
| Meters | `meter.ok` / `meter.hot` / `meter.over` | #4fc27a / #e3c04f / #e05a4f | a bar's zones: to -12 dB, to -3 dB, above |
| | `meter.clip` / `meter.unlit` / `meter.well` | #ff3b30 / #3b2a2c / #23272e | the clip light lit and unlit, the bar's well |
| Timeline | `timeline.row` / `timeline.row_alt` | #1c2128 / #20252d | the tracks' alternating rows |
| | `timeline.header` / `timeline.header_target` / `timeline.tab` | #282e38 / #2d3541 / #323a46 | a track header, the target track's, an unlit tab |
| | `toggle.locked` | #f4c36a | a lit lock button (the other lit buttons use `accent`) |
| | `text.on_bright` | #15181d | ink on a lit button, a badge or the target tab |
| Clips | `clip.video` / `clip.audio` / `clip.graphic` / `clip.missing` | #365c88 / #316a62 / #775199 / #743f48 | a clip's body by kind (a media label colour, which is data, replaces it) |
| | `clip.outline` / `clip.selected` | #7087a0 / #f4c36a | a clip's border |
| | `clip.trim` / `clip.trim_selected` | #a8bed5 / #f9d68f | the trim handles |
| | `clip.waveform` | #96dcc8 at alpha 150 | the waveform on a clip |
| | `keyframe.volume` | #ffd166 | the volume line and its keys |
| | `sound.dialogue` / `sound.music` / `sound.effects` / `sound.ambience` | #5aa9e6 / #c58af0 / #f0a35c / #7cc59a | the D / M / E / A badge |
| Dragging | `drop.valid` / `drop.invalid` | #82e0c2 / #ff899c | the dashed outline of a place a clip may or may not go |
| | `drop.valid_fill` / `drop.invalid_fill` | #64d2b9 / #e65569 at alpha 45-65 | the ghost's fill |
| | `drop.valid_row` / `drop.invalid_row` | #387a67 / #a23945 at alpha 65 | the wash over the track a drop is aimed at |
| | `range.ruler` / `gap.fill` | #50a0dc at 60 / #58a6ff at 55 | the In / Out range in the ruler, a selected gap |

The values above keep today's look: most painted colours collapse onto the nearest theme colour. A visual check of
every panel before and after (benchmarks/ui_screenshots.py) is part of the work. Done for the timeline and the
meters on 12 November (an offscreen picture before and after, compared pixel by pixel): the meters are identical;
on the timeline the body, the ruler, the text and the grid lines moved by one to three levels onto the theme's
colours, and the confidence strip now uses the theme's ok / warning / danger (softer than the old green, amber and
red) - rows, headers, clips, badges and overlays are unchanged.

## Spacing, radius, type

- Spacing: 4, 8 and 12 px only (`space.1/2/3`). Panel margins of 6 px are rounded to 8.
- Radius: 4 px for controls and 6 px for cards and tiles.
- Type: Segoe UI 9 pt body, 8 pt caption, 10 pt section title (semi-bold). The roles already exist as
  `role="caption"`, `role="hint"` and section labels.

## The small kit (one implementation each)

`hint`, `caption`, `section_title`, `EmptyState(text, action)`, `Chip`, `IconButton` - built in ui_kit.py, styled
by role in ui_theme.STYLESHEET (QToolButton[role="chip"], [role="icon"]). An IconButton refuses an empty tooltip.
The Brand Kit, Templates / Recipes / Skills and Sound panels use the kit; the other panels' own copies move to it
when they are next touched. The grid browser's tile is a QListWidget item in icon mode (a preview, or a card in the
theme's colours with the kind and the name), so no separate `Tile` widget was needed.

Added 13 November (plan v2 B7, "Learn and Auto Edit panels clearer", the template fields, the Publishing composer):

- `CollapsibleGroup(title, caption, key=...)`: a heading row (a chevron IconButton and a section title; a click on
  either folds or opens the body) with `add(widget)` / `add_layout(layout)`. With a `key` it remembers whether it was
  open in a `PanelMemory`.
- `PanelMemory`: small JSON values by key, in memory until `attach(path)` names the file, then read once and written
  on every change; a damaged file is an empty memory. `panel_memory()` is the one memory the panels share: the Auto
  Edit and Learn panels attach it to `<data>/panels.json` the first time they show, by finding `data_dir` up their
  parent chain (no window code). A test gives a panel its own `PanelMemory()`.
- `StepStrip(["Intent", "Platforms", ...])`: numbered steps in a FlowLayout, each with a state - `waiting` (a faint
  circle), `now` (a dot in the accent, bold words), `done` (a check in state.ok), `blocked` (an alert in
  state.danger) - and the words a screen reader says.

Where they are used: the Auto Edit panel (groups by the job: Plan with AI, Clean a talk, Make, Captions, Shorts,
Sound, Settings and setup; tool rows are FlowLayouts, so a narrow dock wraps them and nothing overlaps; an
EmptyState in each group with a clip tool while no clip is selected; every button's tooltip is its menu command's
ui_command_catalog entry - one source of words), the Learn panel (Learn a style, This style with the Learn report,
Style DNA, Your notes and rules, Share; the empty style list is an EmptyState whose one button learns from many
videos), the Template section (template_panel.py: sections by kind - Words, Choices, Colours, Pictures, Font and
size, Timing, Items - or the parameter's own "section"; its "help" under the control; choice and toggle controls
ready for the format), and the Publishing composer (extensions/publishing/release_panel.py: one page per video with
a StepStrip - Intent, Platforms, Texts, Checks, Approve - and a "Next: ..." line; the export audit's record and
override stay at the approval).

Checked at 1366 x 768 (tests/test_panels_at_1366.py, in the real window): Complete Edit and "Learn a style" are
visible without scrolling, and no row's controls cover each other.

## Icons

Lucide icons, release 1.61.0 pinned by commit (ISC licence, with the MIT notice of the drawings from Feather:
resources/icons/LICENSE; DEPENDENCIES.md has the row). 181 SVG files, each checked to be a plain drawing and listed
with its SHA-256 in resources/icons/icons.json. ui_icons.icon(name, token) tints them from the tokens through
QSvgRenderer (normal, disabled and checked pictures at 100-200 % scale), cached per name, colour, size and scale. A
new icon is fetched from the same commit and added with scratch tooling that repeats the checks; a test fails for
any icon the code names that is not there. Used so far by the Templates grid and the timeline's wrench; next the
transport, the tools strip (row 13), the track headers and the panel menus.

## Order of the work

1. DONE: `ui_theme.TOKENS` + `color(name)` + the test that forbids raw hex outside ui_theme (with an allow-list for
   data colours).
2. DONE except main_window's three: move the painters - timeline_widget, effects_panel, canvas_view, audio_meter,
   scopes, curve_editor, learn_panel, canvas_tools, transcript_panel. Compare screenshots before and after.
3. DONE: the kit and the icons.
4. DONE (part 1): the thumbnail-grid browser, Templates first. Part 2: hover previews, drag to the timeline,
   Brand Kit colours, then the same grid for effects, bin icons, looks and easing.

Light and high-contrast themes come later (P3). They only need a second set of token values.
