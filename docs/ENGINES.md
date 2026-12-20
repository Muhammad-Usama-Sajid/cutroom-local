# Motion graphics engines (Remotion, HyperFrames)

Cutroom can place professional animated lower thirds, titles and name cards made with **Remotion** or
**HyperFrames** (the owner's decisions R20, Q17, X5 and 58). The research, the licences and the measurements are in
docs/RENDER_ENGINES.md; the licences are also in DEPENDENCIES.md. Code: `engines.py`; tests: `tests/test_engines.py`.

## What Cutroom does and does not do

- Cutroom **never ships an engine**. You install Node.js and the engine yourself, in a folder of your own. Cutroom
  only finds it and runs its renderer, like any outside program.
- Cutroom never runs `npx`, `init` or `add`, never gives Remotion a licence key (that turns its telemetry on), and
  turns HyperFrames' telemetry, update check and skills off.
- A HyperFrames composition whose scripts load or use GSAP is refused (GSAP's licence does not allow Cutroom).
- Remotion's free licence covers you as an individual (decision 58). Anyone else who uses it must qualify for
  themselves (a company of 4 or more people needs Remotion's company licence).

## Where Cutroom looks

In this order, each folder once:
1. the folders in `engines.json` in Cutroom's data folder: `{"folders": ["D:\\projects\\CutroomEngines"], "node": ""}`
   (`node`: the path of node.exe, or empty);
2. the `CUTROOM_ENGINES` environment variable (folders split by `;`);
3. `%USERPROFILE%\CutroomEngines`.

On this PC the engines are in `D:\projects\CutroomEngines`, so add it to `engines.json` (or `CUTROOM_ENGINES`).
Node.js is found from the setting, then the PATH, then `%ProgramFiles%\nodejs`.

Inside a folder:
- `remotion\<project>\` with `node_modules\@remotion\cli` and `src\index.ts`; its compositions are read from the
  `<Composition id=... width=... defaultProps=...>` lines in `src\` (no Node needed to list them);
- `hyperframes\<project>\index.html` with `data-composition-id`, and `hyperframes\node_modules\hyperframes`; the
  composition is named after the folder and its settings come from `data-composition-variables`.

A setting's kind comes from its default value: `#rrggbb` is a colour, `true` / `false` a switch, a number, words
are text; `fontFamily` / `fontFile` are the font.

A HyperFrames **collection** is a folder `hyperframes\<collection>\` with a `made.json` in it: each sub-folder
with an `index.html` is one composition, named `<collection>/<page>`, and the collection's `fonts\` folder is
copied into every render job beside the page. The pages Claude makes live in the collection `vidu-made` (below).

## New animations made by Claude (Remotion or HyperFrames)

When no ready piece pictures a line, the edit design may ask for a NEW animation ("make") and choose its engine
("engine", decision 83, 20 Nov 2026: "Connect HyperFrames now, not last"):

- **HyperFrames** (`hyperframes_maker.py`, folder `hyperframes\vidu-made\<Name>\index.html`): for words and
  typography, lists and checklists, steps, simple drawn shapes and icons, data cards, bars and counters. Claude
  writes only the markup, its CSS and a plain JavaScript `function draw(t, v, k)` - no GSAP, no library, no
  network. Cutroom writes the page around it: the root (`data-composition-id`, `data-no-timeline`, the length and
  size), the settings as `data-composition-variables`, its own fonts (Noto Sans, Instrument Serif italic, Noto
  Nastaliq Urdu as `@font-face` from `fonts\`, so nothing is fetched), a transparent background, and Cutroom's kit:
  it calls `draw` on every frame HyperFrames seeks to (its `hf-seek` event) and gives easing keys, fades, glass
  boxes, numbers and words that fit and never get smaller than readable on a phone (2.8 % of the short side).
  Checks before it is kept: the house rules (no GSAP, network, files, media, timers, clock, `Math.random`, CSS
  animation or transition, injected code, tiny fixed font sizes), then one render through `engines.py` and three
  frames (something shows halfway; the background stays transparent). A wrong answer, a failed render or a bad
  frame gets ONE correction round; a failure keeps nothing. `made.json` records each page (engine, description,
  words, settings, renders); `reuse()` gives a page made before for the same moment again (new short words go into
  its `words` setting) without asking Claude.
- **Remotion** (`animation_maker.py`, folder `remotion\vidu-made`): complex motion and the b1v03 helpers, checked
  with TypeScript as before.

A made HyperFrames piece is placed like a made Remotion piece: `engine.render_layer` at its line, behind the
speaker when his person mask is given and the piece reaches his head, in the look's accent colour. Its composition
is recorded as `hyperframes:vidu-made/<Name>`: a composition named with its engine first is rendered with that
engine (`engines.split_engine`).

Measured on this PC (20 Nov 2026): a made HyperFrames page, 2.5 s at 720x1280, rendered in 26 s.

## In the window

Picture and Motion > Insert Motion Graphics (Remotion / HyperFrames)... (engines_dialog.py): the engine folder
(Change... saves it in `<data>/engines.json`), the compositions with their words as fields (Urdu right to left), the
start time (the playhead), Render with progress and Cancel - then the clip lands on a new top track as one undo.
Only the words change (question 171); for Urdu words use HyperFrames (Remotion shows a Naskh fallback, question 168).
Renders are kept in "Cutroom Motion" beside the saved project (the data folder's "motion" before the first save).

## The command

`engine.render_layer` (`Editor.render_engine_layer`):

```json
{"cmd": "engine.render_layer", "args": {"engine": "remotion", "composition": "LowerThird", "start_ms": 2000,
 "props": {"title": "ساتھ ناشتہ", "subtitle": "Breakfast together"}}}
```

- Renders at the **sequence's size and frame rate** (the composition keeps its length in seconds) to a
  transparent **ProRes 4444** `.mov`, one render at a time, with progress, Cancel and a time cap (30 s per second
  of motion, at least 2 minutes). Cancel and the time cap end the engine and its browser.
- One retry on the failures seen when memory is short; the result is checked with ffprobe (ProRes, alpha, size,
  frames) before it is used.
- The file is named by the request, so the same request again reuses it (no second render).
- Then **one undo**: the file goes into the Media Bin and onto a new "Motion graphics" video track on top at
  `start_ms`, sound off.
- **Urdu**: with no font chosen, Urdu settings get Noto Nastaliq Urdu; `font` can name another Cutroom font
  (Gulzar, Noto Naskh Arabic, Amiri, Noto Sans, Amiri Quran) for every text setting.
  - HyperFrames: Cutroom renders a copy of the composition with the font file and an `@font-face`, and Urdu
    settings get `unicode-bidi: plaintext` (a line that starts in Urdu runs right to left).
  - Remotion: only through the composition's own `fontFamily` / `fontFile` settings (Cutroom copies the font file
    to `public\cutroom-fonts\` and passes its name). The test composition `LowerThird` has neither, so it keeps its
    own font: the browser still shapes Urdu right to left, in a Naskh fallback font (the result's `notes` say so).
- Owner-only (`auto_plan.NOT_FOR_MODELS`): a render runs Node and a browser for up to minutes, and the Remotion
  licence is the owner's own. The window, a plan of the owner's or the command line may run it; AI models do not.

The Editor's `engine_runner` (None: found from the settings), `engine_folder` (where renders go; None: a temporary
folder), `engine_data_dir` (where `engines.json` is), `engine_progress(fraction, text)` and `engine_cancel` (a
`threading.Event`) are set by the window. Tests and the command's example use `engines.FakeRunner` (no Node).

## Measured on this PC (15 Nov 2026, i7-9750H, other work running)

| Render | Time |
|---|---|
| Remotion `LowerThird`, 3 s, 1080x2048, first run (bundling) | 42 s (the CLI by hand) |
| Remotion `LowerThird` through engines.py | 27 s, then 23 s |
| HyperFrames `lower-third`, 3 s, 1080x2048, Gulzar | 45 s |
