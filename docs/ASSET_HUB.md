# Asset Hub extension (order of work step 12; the owner's addendum r3 section 7)

The contract the implementers build against, written before the code. The extension finds, downloads, licenses and
finishes free assets (photos, video, icons, sound effects, textures) and generates pictures when a key allows it;
Auto Edit, Template Studio and manual editing use the same path. Cutroom works fully without it.

Package: `extensions/asset-hub/` (extension.json api_version 2, `main.py`, `hub.py` the logic without Qt,
`sources.py` one class per source, `panel.py`, `VERSION`, `README.md`, `CHANGELOG.md`, `tests/`,
`templates/*.json` three finishing templates, `samples/` one CC0 icon and one CC0 photo for the examples);
`build_asset_hub.py` makes `dist/CutroomAssetHub-<version>.zip` and, with Inno Setup, `installer/asset-hub.iss`
builds `CutroomAssetHub-Setup-<version>.exe`, like Template Studio.

## 1. Core additions (Extension API v2.1, additive; docs/EXTENSION_API_V2.md gains the rows)

| Call | Permission | What it does |
| --- | --- | --- |
| `api.register_command(spec: dict)` | `command_layer` (new; "Add commands to Cutroom's command layer: Auto Edit can plan with them, the Self-Test runs their examples") | Registers a command-layer command owned by the extension. `spec`: `id` ("<prefix>.<verb>", the prefix is the manifest's `command_prefix`, here `asset`), `title`, `description`, `use_when`, `params` (list of {name, type, required, description, default, choices}), `result`, `reversible`, `destructive`, `goals`, `handler(editor, **args)`, `example` ({"fixture", "args", "expect"}). The manager installs the handler as an Editor method `ext_<id with _>_<verb>` (so every dispatch site, `getattr(editor, spec.method)`, works unchanged: dry run, headless, recipes, the Self-Test, the catalog) wrapped by `command_layer._wrap`, and unregisters it (and removes the method) when the extension is disabled or removed. A second registration of the same id by another extension is refused. The catalog written to docs/commands never contains extension commands (it is written without extensions). |
| `api.register_fixture(name, factory)` | `command_layer` | A command fixture for the examples: `factory() -> (editor, refs)`; the name is `<extension id>` or `<extension id>-<suffix>`; removed with the extension. |
| `api.check_media(path) -> dict` | `media_import` | The content policy's `check_file` (cached per file): `{"status": "ok" / "held" / "blocked", "score": float}`. "held" and "blocked" are never shown as results. |
| `api.asset_library` | `asset_library` (new; "Read and add to the asset library: pictures, icons, LUTs, sounds and video with their licences") | The core AssetLibrary of the data folder: `search(query, kinds=None) -> list`, `add(path, kind, name="", tags=(), provenance=None) -> record`, `get(asset_id) -> record`, `path(asset_id) -> Path`, `derive_image(asset_id, crop=None, size=None, name=None) -> record`, `recolor_icon(asset_id, color, size, name=None) -> record`, `remove(asset_id)`. |
| `api.secrets.get(name) -> str`, `api.secrets.set(name, value)` | `network` | Keys for the extension's own services, DPAPI-protected like the app's provider keys (`ai_providers._dpapi`), in `<data_dir>/secrets.json`; removed with the extension. |
| `api.playhead_ms -> int` | `read_project` | Where the owner is (0 on a host without a timeline); the frame there comes from the existing `api.render.frame(project_dict, at_ms, out_png)` (for colour matching). |

Core changes beside the API: `asset_library.KINDS` gains `"video"` (.mp4 .mov .webm .mkv) and `"audio"`
(.mp3 .wav .ogg .flac .m4a), `PROVENANCE_FIELDS` gains `credit` (the text the licence requires, "" when none),
`licence_url`, `source_id` (the item's id at the source) and `use` ("commercial" / "noncommercial" / "unknown");
the record's `added` is the download date. `main_window.apply_library_asset` places video and audio in the Media
Bin like images. The Self-Test's extensions part runs, for every command-layer command an extension registered,
the same check as the commands part (`check_command`: run, validator, undo exact, redo, the picture check), then
the self_check, then every menu command, then the removal.

## 2. Sources and licences (`sources.py`; researched November 2026, re-checked by the owner before selling)

| Source | Kinds | Key | Safe search | Licence record |
| --- | --- | --- | --- | --- |
| Pexels | photo, video | key (free) | curated; results also classified | Pexels License: commercial, no attribution required (credit offered), no standalone redistribution |
| Unsplash | photo | key (free) | `content_filter=high` | Unsplash License: commercial, no attribution required (credit offered), no standalone redistribution, no competing service |
| Pixabay | photo, video, music | key (free) | `safesearch=true` | Pixabay Content License: commercial, no attribution required, no standalone redistribution |
| Openverse | photo, illustration, audio | none | `mature=false` | per item (CC0, CC BY, CC BY-SA...; ND and NC flagged); the item's licence URL and creator stored |
| Wikimedia Commons | photo, illustration, historical | none | results classified | per item from `extmetadata` (LicenseShortName, Artist, Credit, LicenseUrl) |
| Iconify | icon (SVG) | none | n/a | per icon set (the set's licence from the collections list: MIT, Apache, CC BY, ISC...; CC BY sets carry a credit) |
| Freesound | sound effect | key (free; search and HQ previews) | results classified by text only | per item (CC0, CC BY, CC BY-NC); the preview MP3 is what is downloaded (question 24) |
| Poly Haven | texture (JPG), HDRI | none | n/a | CC0 |
| Flaticon | icon | no API (Premium) | n/a | browser import: Import From Browser Download records the credit "Icon by <author> on Flaticon" |

`LICENCES` is one table: `{name: {"commercial": bool, "attribution": bool, "redistribution": False, "share_alike":
bool, "no_derivatives": bool, "url": str}}`; every result and every library record carries `licence` (the name),
`licence_url`, `credit` (the required text, "" when optional) and `use`. The guard `allowed(record, intent)` with
intent `"video"` (used inside an exported video, the usual case), `"commercial"`, `"redistribute"` answers
`(ok, reason)`; `asset.fetch` refuses a record whose terms forbid the intent (ND items may be used unchanged only:
`asset.finish` refuses them); a NC item is allowed with the use recorded as noncommercial and shown in the panel
and the review. `credits(project)` lists, for every project source whose path is a library file, the credit line
the licence requires (or the offered one when the owner asked for credits anyway) - the panel's Copy Credits and
the Publishing extension (step 13) read it.

Network: `urllib.request` through one `Transport` object (`get_json(url, headers, params)`, `download(url, target,
max_bytes)`), 20 s timeouts, 100 MB per file, the extension's user agent "CutroomLocal-AssetHub/<version>"; tests
use a fake transport with canned answers (no test touches the network). Results are cached per query for the
session; downloads go to `<data_dir>/downloads/<source>/<id>.<ext>` first, through `api.check_media`, then into
the asset library (a blocked or held file is deleted and never listed). Thumbnails are fetched on a job thread and
classified before they are shown.

## 3. Gemini and generation (`hub.capabilities`)

`capabilities(key)` asks `GET /v1beta/models` once per session and reads what the key allows: text (a model with
`generateContent`), image (a model whose name contains `image` with `generateContent`, or an `imagen` model with
`predict`), video (`veo` with `predictLongRunning`); a 403 or an empty list means none. Text work (B-roll search
terms from the transcript, hook ideas, caption translation is NOT here) uses the app's provider through
`api.providers.make("asset-hub")` - the app asks the consent once; before any transcript text is sent to a free
Gemini key the extension shows its own notice once ("free-tier content may be used by Google to improve its
products"; `settings["free_tier_notice_shown"]`). Image generation (`asset.generate`) runs only when the key has
image access; otherwise it falls back to a **placeholder card** made locally (the prompt's words on a Brand Kit
colour, labelled "placeholder" in provenance and in the panel) so a plan is never stuck. Every generated picture
goes through `api.check_media` before it is saved; the prompt itself is refused by the extension's own short word
list (`hub.prompt_problem(text)`; the core has no prompt list - the policy judges pictures).

## 4. Commands (registered through `api.register_command`; fixture `asset-hub`: a basic editor plus the two
samples in the library and the playhead at 2 s)

| Command | Args | Result | Example |
| --- | --- | --- | --- |
| `asset.search` | `query`, `kinds` (list), `sources` (list, default `["library"]` then the online ones the keys allow), `limit` (default 24) | a list of result dicts (`source`, `id`, `kind`, `title`, `creator`, `licence`, `credit`, `thumbnail`, `url`, `width`, `height`, `duration_ms`, `use`) - no change | `{"query": "icon", "sources": ["library"]}` expect same |
| `asset.fetch` | `source`, `id` (or `library_id`), `to` ("bin" default, "timeline" places at the playhead on the first free video / audio track), `name` | the new source id (and clip id) - one undo step; the file is in the library with its licence | `{"source": "library", "id": "$sample_icon", "to": "timeline"}` expect change |
| `asset.generate` | `prompt`, `kind` ("image"), `size` ("1024x1024" / "16:9" / "9:16"), `to` | a library record and the source id - a placeholder card when no key allows images (the example path) | `{"prompt": "a calm blue card", "to": "bin"}` expect change |
| `asset.finish` | `source_id` (a project source that is a library picture), `ops`: list of {"op": "recolor", "color": "#hex"} / {"op": "crop", "aspect": "16:9"} / {"op": "match_color", "at_ms": int} / {"op": "remove_background"}, `animate` ("" / "pop-in" / "ken-burns" / "icon-spin"), `start_ms`, `duration_ms` | a derived library record, its source id, and the instance clip id when animated - one undo step | `{"source_id": "$sample_icon_source", "ops": [{"op": "recolor", "color": "#ff8800"}], "animate": "pop-in"}` expect change |
| `asset.credits` | `format` ("text" / "markdown") | the credit lines for the open project - no change | `{"format": "text"}` expect same |

Finishing: `recolor` uses the core `recolor_icon` (SVG) or a hue shift for raster icons (same `asset_library`
helper, new `recolor_image`); `crop` uses `derive_image(crop=...)` centred; `match_color` reads the mean colour of
the frame at `at_ms` (`api.render.frame`) and tints the asset 20 % toward it (a derived image); `remove_background` uses the core
person segmentation on a still (`subject_isolation.segment_image`, new, one frame of the same model) and refuses
with "no person found" otherwise. `animate` inserts one of the three bundled templates (`pop-in`, `ken-burns`,
`icon-spin`: template.json v2 with an image parameter, saved into the core library through `api.templates.save` at
activation, ids kept in settings) with the asset as the picture, through `template.insert`. Every finishing step
uses the Brand Kit when the project has one (`api.brand_kit()`: the accent colour as the default recolour).

## 5. The panel (`panel.py`; `api.add_panel("hub", "Asset Hub", factory)`; Window menu toggle; the Graphics workspace)

Search box; kind buttons (Photos, Video, Icons, Sounds, Textures); source chips (the library always; an online source
is on when its key exists or it needs none; Keys... opens the per-source key dialog, DPAPI-protected); the results
grid (thumbnail, title, creator, licence badge: green "free", amber "credit required", grey "NC"); for the chosen
result: Add to Library, Add to Timeline (fetch to the playhead), Finish... (the ops with a preview), Generate...
(prompt + size; says "placeholder" when the key has no image access and why); Copy Credits; Import From Browser
Download (a file dialog + source / author / licence fields, for Flaticon and the like). Everything slow runs through
`api.run_job`; the panel never blocks the editor. Every refusal is a sentence (the licence reason, the policy
verdict, the missing key with where to get one).

## 6. Self-check and tests

`self_check(api)`: searches the library for the sample icon, fetches it to the bin, finishes it (recolour to the
kit's accent), generates a placeholder card, lists the credits, removes what it added - no network, no key.
The extension's tests (fake transport; a scripted classifier through `api.check_media` of the test host): each
source's parser from canned answers (including a Wikimedia item with CC BY-SA, an Openverse ND item, an Iconify
CC BY set), the licence guard table, capabilities from canned model lists (none / text / text + image), the content
filter discarding a flagged result, download size limit, the placeholder card, credits for a project, the commands'
examples (through the core `check_command` where the core is importable), the panel's buttons (offscreen). Core
tests: `register_command` / `register_fixture` life cycle (registered, in the catalog of the session, planned by
Auto Edit, the Self-Test runs the example, gone after disable / remove), `check_media`, `asset_library` on a test
host, `secrets` round trip, the new KINDS and provenance fields, `segment_image`.

## 7. Questions (QUESTIONS/OPEN.md 24-26, defaults in use)

24. Freesound originals need OAuth2 (a browser sign-in); the HQ preview (MP3, same length) is what the Hub
    downloads. Default: previews. 25. Each online source's key lives in the extension (DPAPI), separate from the
    model keys. Default: yes. 26. Until the Publishing extension exists, credits are copied by hand (Copy Credits)
    and written as `<export>.credits.txt` beside every export that uses a credited asset. Default: both.
