# Adding a preset

This is the contract every new motion preset must meet before it is kept.
A preset is a ready graphic the edit brain can NAME and fill with words. The brain never designs one.

The registry (`preset_registry.py`) holds one record per preset. The brain reads it through
`preset_registry.choose(...)`. A preset with no record is not used by the brain, and a test fails.

## 1. Where a preset lives

| Kind | Code | Command | Record id |
|---|---|---|---|
| Motion overlay | `motion_overlay.PRESETS` (and `motion_presets.PRESETS`, `motion_presets.UI_PRESETS`, `anim_library.PRESETS`) | `graphic.insert_motion_overlay` | `overlay.<name>` |
| UI moment | `reference_match.MOMENTS` | `graphic.insert_ui_moment` | `moment.<name>` |
| Footage layout | `footage_layouts.METHODS` | `layout.*` | `layout.<method>` |
| Speaker layout | `motion_presets.LAYOUTS` | `layout.speaker` | `speaker.<name>` |

## 2. What you write in the code

- The preset itself, its builder, and its one-line words in its `PRESETS` text (what it shows, its text, title,
  items and modes). The registry shows these words as they are. Do not write them twice.
- Its modes in `MODES` (or `UI_MODES`), its item limits in `ITEM_LIMITS` (or `UI_ITEM_LIMITS`), its value range in
  `VALUES` (or `UI_VALUES`). The registry reads them from there.
- What it needs: `NEEDS_ASSET`, `NEEDS_IMAGE`, `UI_ICON_COUNTS` (icons). A footage layout says "The clip needs a
  person mask" in its catalog text when it needs one.
- Colours only through the motion look: `look.palette["<role>"]` (roles in `motion_look.PALETTE_ROLES`) and the
  context's `["accent"]`. The registry finds the roles by reading the builder's source. A colour written as a hex
  value is not a role: use a role, so a Brand Kit and every look can change it.
- Its command catalog entry: the preset in the `preset` (or `moment`, `layout`) choices and every mode in the
  `mode` choices (`command_catalog.py`).
- Its knowledge card in `knowledge/cards/` (`animation_library.json` "presets", `ui_moments.json` "moments" or
  `layouts.json`): `when`, `not_when`, `why`, `where`, `how`, `by_kind`, `pairs_with`, `limits`. The registry shows
  `when`, `where` and `not_when` from there.

## 3. The record: one row in `preset_registry.TRAITS`

Only the judgment is written by hand. One row, with `_t(...)`:

| Field | What it means |
|---|---|
| `fits` | The moment kinds it is made for, the best first. Kinds are in `preset_registry.KINDS`: number, percent, price, time, days, rating, growth, list, long_list, steps, question, contrast, comparison, wrong_idea, name, place, quote, chapter, ending, page, messages, series, people, effort, change, many, calm, news, prayer_times, key_phrase, thing, owner_quote. |
| `requires` | Kinds that must ALL be there too (a bar chart needs a number and a list). |
| `energy` | calm, medium or high. A calm video never gets a high preset. |
| `places` | top, middle, bottom, side, full or point (it points at a thing in the picture). |
| `face_free` | True when it needs an area with no face. |
| `aspects` | vertical, landscape, or both. Give only the shapes you checked. |
| `islamic` | yes, no (never in an Islamic video) or only (Islamic videos only). |
| `playful` | True for a playful or decorative piece. It is never used in an Islamic video. |
| `standalone` | False when it only goes with another graphic (an underline under words on screen). |
| `family` | The edit brain's family: overlays, icons, cards, framing, transitions or captions. |
| `mode_for` | The mode to use for a kind: `{"list": "checklist"}`. Each mode must be one of the preset's modes. |
| `avoid` | Only when the knowledge card's `not_when` does not say it. |

Everything else in the record (its words, modes, items, value, needs, palette roles, the card's when / where /
not_when) is filled from the code and the cards when the registry is built.

## 4. The rules every preset keeps

- Never over recitation, a Quran verse, a hadith or a dua. The command must refuse a protected part.
- Never put an Arabic quotation in a card, a pill or a bubble (`motion_presets._check_words`).
  `choose()` gives nothing for such a moment (`preset_registry.sacred`).
- A hadith or dua card shows only the owner's own translation, never a generated one (kind `owner_quote`).
- No music-like or playful piece in an Islamic video. Nasheeds are not music.
- No real app screens, no brand logos, no emoji faces.
- Urdu: shaped right to left, in the look's Nastaliq; the layout turns round for it.
- One accent colour per video. The same look for every graphic of the video.
- In 200-400 ms, out 150-300 ms. Parts of one card 60-120 ms apart. Smooth easing, never linear.
- Off the face and off the captions; inside the safe area.

## 5. The quality bar

Only high-end pieces are kept (the owner, 16 November: "only HIGH-END like the training videos I gave").

1. Draw one frame of the new preset at its fullest moment (`motion_overlay.build_plan` then
   `overlay_renderer.render_frame`, or the MCP tool `cutroom_frame` on a test project).
2. Put it beside a frame of the training batch that shows the same kind of graphic
   (docs/research/training-batch1/README.md and its contact sheets).
3. Measure, do not eyeball: size as a share of the frame, place, corner radius, border, shadow, font sizes, the
   accent's share, timing of each part.
4. Keep it only if it is as polished as the training frame. If not, fix it or drop it. A generic, clip-art-like
   piece is not kept.

## 6. Tests

- `tests/test_preset_registry.py` fails when a preset of the code has no record, or a record names a preset the
  code does not have. Add the TRAITS row and the test passes.
- It also checks: the record's command and arguments are in the command catalog, each `mode_for` mode is a real
  mode, the kinds are known, the palette roles are real roles, and `fill()` gives arguments the command accepts.
- Add a meaning test when the preset adds a new kind of moment: a sentence of that kind (in English, Roman Urdu
  and Urdu) must choose it, and a sentence of another kind must not.
- The preset's own module test (for example `tests/test_anim_library.py`) checks its plan in English and Urdu,
  its place, its timing, and that it refuses a protected part.

Run (PowerShell):

```
$env:QT_QPA_PLATFORM='offscreen'; $env:OPENBLAS_NUM_THREADS='1'
.\.venv\Scripts\python.exe -B -m unittest tests.test_preset_registry
```

## 7. How the brain chooses

`choose(moment_text, kind="", energy="medium", aspect="vertical", islamic=False, used=(), count=3,
have=("text", "clip"), families=None)`:

1. It reads the moment's words with simple offline rules (English, Roman Urdu and Urdu; no network, no model) and
   finds its kinds with a strength (`preset_registry.kinds`). A sacred moment has no kinds and gets nothing.
2. It keeps the presets that suit the aspect, the energy, the Islamic rules, what the caller has (`have`: a
   picture, icons, a person mask) and the allowed families. Companions (`standalone` False) are left out.
3. It scores each by its best matching kind (the first kind in `fits` counts most) and a small bonus for the same
   energy.
4. Presets already used go after every other one that fits (the least used, then the least recent, first).
5. Ties keep the registry's order, so the answer is always the same.

`fill(record, moment_text)` then gives the command and the arguments from the moment's own words (the number, the
list items, the name, the question). The caller adds the time, the place, the clip and any asset.
