# Asset Hub (Cutroom Local extension)

Finds, downloads, licenses and finishes free assets - photos, video, icons, sound effects, textures - and generates
pictures when a Gemini key allows it. Auto Edit, Template Studio and manual editing use the same path: the asset
library first, then the free online sources, then generation. Every asset enters the library with its source,
creator, licence, required credit and download date; the licence guard refuses what the terms forbid; every
picture passes Cutroom's content check before it is shown or kept. Cutroom works fully without it.

Component: **extension** (`extensions/asset-hub`, its own version in `VERSION`). It talks to Cutroom through
Extension API v2 with the v2.1 additions of docs/ASSET_HUB.md (`register_command`, `register_fixture`,
`check_media`, `asset_library`, `secrets`, `playhead_ms`) and the command layer; its command handlers act on the
editor the command layer gives them.

## What it does

The panel ("Asset Hub" in the Window menu; shown in the Graphics workspace):

1. **Search.** Words, a kind (Photos, Video, Icons, Sounds, Textures) and the sources: the library is always
   searched; an online source is on when it needs no key or has one (Keys...). Results show the thumbnail, title,
   creator and a licence badge: green "free", amber "credit required", grey "NC" (noncommercial only).
2. **Add to Library / Add to Timeline.** The file is downloaded, checked by the content policy, stored in the asset
   library with its provenance, added to the Media Bin and, with Add to Timeline, placed at the playhead on the
   first free track. One undo step. A second fetch of the same item reuses the library copy.
3. **Finish...** Recolour (the Brand Kit's accent by default; SVG icons are recoloured from the SVG, raster icons
   take the colour over their shape), crop (centred, 16:9 / 9:16 / 1:1 / 4:5), match colour (20 % toward the mean
   colour of the frame at a time), remove background (the core's person segmentation on a still; "no person
   found" otherwise), and one of three bundled animations (pop-in, Ken Burns, icon spin: template format v2
   templates with an image parameter, saved into the template library at activation). A derived library picture;
   one undo step.
4. **Generate...** A picture from a prompt through a Gemini key that allows images; otherwise a **placeholder
   card** made locally (the prompt's words on a Brand Kit colour, labelled "placeholder"), so an Auto Edit plan is
   never stuck. The prompt is refused by the extension's own short word list; the picture by the content policy.
5. **Copy Credits.** The credit lines the licences require, one per asset of the open project, for the video
   description. `asset.credits` gives the same list to the Publishing extension.
6. **Import From Browser Download...** A file the browser saved (Flaticon and the like) with its source, author,
   licence and page URL; the credit the licence asks for is recorded ("Icon by <author> on Flaticon").

Everything slow runs on a job thread; the panel never blocks the editor. Every refusal is a sentence: the licence
reason, the policy verdict, the missing key with where to get one.

## Sources and their licences (researched November 2026 - re-check before selling)

| Source | Kinds | Key | Safe search | Licence recorded |
| --- | --- | --- | --- | --- |
| Pexels | photo, video | free key | curated; results classified | Pexels License: commercial, credit optional, no standalone redistribution |
| Unsplash | photo | free Access Key | `content_filter=high` | Unsplash License: commercial, credit optional, no standalone redistribution, no competing service |
| Pixabay | photo, video | free key | `safesearch=true` | Pixabay Content License: commercial, no credit, no standalone redistribution |
| Openverse | photo, illustration, audio | none | `mature=false` | per item (CC0, CC BY, CC BY-SA...; ND and NC flagged); the item's licence URL and creator stored |
| Wikimedia Commons | photo, illustration, historical | none | results classified | per item from `extmetadata` (LicenseShortName, Artist, Credit, LicenseUrl) |
| Iconify | icon (SVG) | none | n/a | per icon set (MIT, Apache 2.0, CC BY, ISC...; CC BY sets carry a credit) |
| Freesound | sound effect | free key | text only; results classified | per item (CC0, CC BY, CC BY-NC); the HQ preview MP3 is downloaded |
| Poly Haven | texture (JPG), HDRI (tonemapped JPG) | none | n/a | CC0 |
| Flaticon | icon | no API (Premium) | n/a | browser import; credit "Icon by <author> on Flaticon" |

The licence table (`sources.LICENCES`) says for each licence whether commercial use is allowed, whether a credit
is required, that standalone redistribution is never allowed, and the share-alike / no-derivatives conditions.
The guard (`hub.allowed(record, intent)`) answers for the intents `video` (inside an exported video, the usual
case), `commercial` and `redistribute`. An **ND** item may be used unchanged only: it can be animated, never
finished. An **NC** item is allowed with the use recorded as noncommercial, shown in the panel and the review. An
unknown licence is refused until the owner checks the item's page.

Pixabay's music is not in its API (the Pixabay API serves photos and video), so Pixabay offers photo and video
here; Freesound originals need OAuth2 (a browser sign-in), so the HQ preview MP3 is downloaded (question 24).
The canned answers in the tests were written from the APIs as documented in November 2026; **re-check each API
and each licence text before selling** (they change; the README of each source says what it allows today).

## Keys and where to get them

Keys... in the panel; each key stays on this PC, DPAPI-protected through the app (`api.secrets`), separate from the
model keys (question 25).

| Key | Where |
| --- | --- |
| Pexels | https://www.pexels.com/api/ (free after signing in) |
| Unsplash | https://unsplash.com/developers (a demo app's Access Key; 50 requests per hour) |
| Pixabay | https://pixabay.com/api/docs/ (the key shown after signing in) |
| Freesound | https://freesound.org/apiv2/apply/ (search and previews) |
| Gemini | https://aistudio.google.com/apikey |

**Free-tier notice.** A free Gemini key covers text models, not image, video or music generation (as of late
September 2026): the Hub reads what each key allows (`GET /v1beta/models`) and falls back to the placeholder card
for pictures. Before any transcript text is sent to a Gemini key the extension shows its notice once: free-tier
content may be used by Google to improve its products (`free_tier_notice_shown` in the extension's settings).

## Commands (for Auto Edit and the Self-Test)

| Command | What | Example on the fixture `asset-hub` |
| --- | --- | --- |
| `asset.search` | results from the library and the sources (no change) | `{"query": "icon", "sources": ["library"]}` |
| `asset.fetch` | a result into the library, the Media Bin and (to=timeline) the timeline | `{"source": "library", "id": "@sample_icon", "to": "timeline"}` |
| `asset.generate` | a picture or a placeholder card into the library and the bin | `{"prompt": "a calm blue card", "to": "bin"}` |
| `asset.finish` | recolor / crop / match_color / remove_background, then an animation | `{"source_id": "@sample_icon_source", "ops": [{"op": "recolor", "color": "#ff8800"}], "animate": "pop-in"}` |
| `asset.credits` | the credit lines (no change) | `{"format": "text"}` |

The fixture is a basic editor with the two CC0 samples (`samples/`) in a temporary asset library, the sample icon
rasterized as a project source, the three finishing templates in a temporary template library, and the playhead
at 2 s. References use the core's `@name` form.

## Questions (QUESTIONS/OPEN.md 24-26, defaults in use)

24. Freesound originals need OAuth2; the HQ preview MP3 (same length) is what the Hub downloads. Default: previews.
25. Each online source's key lives in the extension (DPAPI), separate from the model keys. Default: yes.
26. Until the Publishing extension exists, credits are copied by hand (Copy Credits) and written as
    `<export>.credits.txt` beside every export that uses a credited asset. Default: both (the export side is the
    core's; `asset.credits` gives it the lines).

## Settings

- `credits_always` (false): Copy Credits and `asset.credits` list the offered credit of every library asset, not
  only the required ones.
- `free_tier_notice_shown` (false): set once the notice was shown.
- `template_ids`: the library ids of the three finishing templates (re-saved when missing).
- Downloads are checked in `extensions-data\asset-hub\downloads` and then live in the asset library (the download
  copy is deleted); thumbnails are cached under `extensions-data\asset-hub\thumbnails`.

## Installing

- **Installer:** `CutroomAssetHub-Setup-<version>.exe` finds Cutroom Local and copies the package into
  `%LOCALAPPDATA%\Cutroom Local\extensions\asset-hub`. Then start Cutroom and enable it once in
  Extensions > Manage Extensions. Uninstall removes that folder and nothing else.
- **Zip:** `CutroomAssetHub-<version>.zip` through Extensions > Manage Extensions > Install (folder or zip). The
  install dialog lists the permissions: commands, read_project, edit_project, panel, background_jobs, network,
  media_import, templates, model_providers, render, command_layer, asset_library.
- The extension declares the Cutroom versions it supports (`cutroom_versions` in extension.json: 0.5.0 up to 1.0).

## Building

    .\.venv\Scripts\python.exe build_asset_hub.py [--no-installer] [--skip-tests]

Runs the extension's tests first and refuses to build on a failure; then makes `dist/CutroomAssetHub-<version>.zip`
(the package without tests and compiled files) and, when Inno Setup's ISCC.exe is installed, compiles
`installer/asset-hub.iss` into `dist/CutroomAssetHub-Setup-<version>.exe`. The version comes from `VERSION` and
must match `extension.json`.

## Tests

From the repository root (the hub and install tests need the editor's core modules; no test touches the network):

    $env:QT_QPA_PLATFORM='offscreen'
    .\.venv\Scripts\python.exe -B -m unittest discover -s extensions/asset-hub/tests -t extensions/asset-hub

`tests/test_sources.py`: every parser from canned answers, the licence name table, the Transport's limits and
error sentences. `tests/test_hub.py`: the guard table, capabilities, the content filter, the placeholder card, the
credits, search and thumbnails, fetch / generate / finish with an exact undo, each command's example on the
fixture, the free-tier notice, the browser import, the templates, the self-check. `tests/test_panel.py`: the
panel's buttons, offscreen. `tests/test_install.py`: the manifest, the zip, install / update / remove and the
Self-Test's check through `ExtensionManager` (skipped with the reason until the core's v2.1 permissions exist).

## Files

| File | What |
| --- | --- |
| `extension.json` | The manifest: id, version, api_version 2, cutroom_versions, command_prefix `asset`, permissions, self_check |
| `main.py` | `activate(api)`: the commands, the fixture, the templates, the panel, the menu commands; `self_check(api)` |
| `hub.py` | The logic (no Qt widgets): licences and credits, capabilities, generation, the placeholder card, search, fetch, finish, the command specs and handlers, the fixture, the self-check |
| `sources.py` | One class per source, the licence table, the Transport and the FakeTransport |
| `panel.py` | The PySide6 panel; long work through `api.run_job` |
| `templates/` | The three finishing templates (template format v2) |
| `samples/` | The CC0 sample icon and photo for the examples and the install check |
| `tests/` | `test_sources.py`, `test_hub.py`, `test_panel.py`, `test_install.py` |
