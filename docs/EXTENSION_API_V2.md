# Cutroom Local Extension API, version 2 (order of work step 11)

Version 1 (extensions_examples/README.md) stays supported: a v1 manifest installs and runs unchanged. Version 2 adds
what the owner's Continue Build Instructions ask for (sections 4 and 7): docked panels, media import, background
jobs, a network permission, commands through the command layer, templates, the model providers, a permissions
screen per extension, version compatibility, and an install check the Self-Test runs. Publishing was reserved until
v2.2 (step 13) made it real, skills until v2.4 (step 15).

## 1. Manifest (`extension.json`)

```json
{
  "id": "template-studio", "name": "AI Template Studio", "version": "0.1.0",
  "api_version": 2,
  "cutroom_versions": ">=0.5.0,<0.7",
  "entry": "main.py",
  "author": "Cutroom", "description": "Turns a plain-language description into an editable template.",
  "permissions": ["commands", "read_project", "edit_project", "templates", "model_providers", "render", "panel",
                  "background_jobs"],
  "self_check": true
}
```

- `cutroom_versions`: comma-separated comparisons on `version.APP_VERSION` (`>=`, `>`, `<=`, `<`, `==`). Checked at
  install (refused with the exact reason) and at start-up (the extension is not activated; the manager shows "needs
  Cutroom 0.5.0 to 0.6.x, this is 0.7.0").
- Permissions (v1: `commands`, `read_project`, `edit_project`) plus `templates` (create, save, list and export
  templates and their assets in the core library), `model_providers` (use the app's model providers and stored keys;
  a paid provider still asks the owner once, through the app), `render` (render frames of a project or composition
  to PNG with Cutroom's renderer), `panel` (a docked panel in the workspace system), `media_import` (import files
  into the Media Bin through the app's import, content policy included), `background_jobs` (run work on a worker
  thread with progress and cancel), `network` (declares that the extension talks to the internet; shown on the
  permissions screen). v2.1 (step 12): `command_layer` (add commands to
  Cutroom's command layer: Auto Edit can plan with them, the Self-Test runs their examples) and `asset_library`
  (read and add to the asset library: pictures, icons, LUTs, sounds and video with their licences). v2.2 (step 13):
  `publishing` (upload finished videos to the owner's accounts: sign-in through the platform's own page; nothing is
  sent before Upload) - declared by an extension that uploads; it gates no call of its own (the uploads are the
  extension's own `network` work) and tells the owner on the permissions screen what the extension does. v2.4 (step
  15): `skills` (add skills to Auto Edit's planner, list them and remove the ones the extension added; a skill is
  text, example plans and preferences - no code, no permissions). The install dialog lists each permission with its
  plain description; Manage Extensions shows them per extension.
- `command_prefix` (v2.1, optional): the prefix of the extension's command-layer commands (`"asset"` for
  `asset.search`); 1 to 32 lowercase letters or `_`. Without it the prefix is the extension id with every non-letter
  as `_` (`asset-hub` -> `asset_hub`).
- `self_check`: the entry defines `self_check(api) -> dict` (or raises); the Self-Test's extensions part runs it on
  a temporary copy of the data folder and reports its result (`{"ok": True, "detail": "..."}`).

## 2. The API object (`activate(api)`)

v1 calls unchanged: `api.add_command(title, callback, shortcut=None)`, `api.project_snapshot()`, `api.edit(op)`,
`api.show_status(text)`, `api.log`. New:

| Call | Permission | Effect |
| --- | --- | --- |
| `api.run_command(command_id, args: dict) -> result` | edit_project | One registered command through the command layer (`command_layer.run` with source `extension:<id>`), validated, logged, one undo step |
| `api.dry_run(command_id, args) -> dict` | read_project | `command_layer.dry_run` on a copy |
| `api.templates.validate(template) -> list[str]` | templates | `template_format.problems` |
| `api.templates.save(template, assets=None, fonts=None, preview=None) -> id` | templates | into the core library (`Editor.template_store`) |
| `api.templates.list()`, `.get(id)`, `.delete(id)` | templates | the library |
| `api.templates.instantiate(template_or_id, values, aspect="")` | templates | the instance's inner project (for previews) |
| `api.templates.format_spec()`, `.examples()` | templates | `template_format.FORMAT_SPEC`, `EXAMPLES` (for Copy Prompt) |
| `api.providers.list() -> [{"id", "title", "leaves_pc", "configured"}]` | model_providers | the app's providers |
| `api.providers.choice(task="plan") -> {"provider", "model", "endpoint"}` | model_providers | the app's current choice; `task` may be the extension's own key (e.g. `"template-studio"`): the app keeps a choice per task |
| `api.providers.for_video(task="plan") -> {"provider", "choice", "mode", "leaves_pc", "title"}` - v2.5 (plan v2 B11) | model_providers | the task's provider for the OPEN video's Local / Paid / Mixed mode, routed as Auto Edit routes its own tasks (`AISettings.routed_choice`; the mode is asked once per video when it was never chosen); a paid provider is asked for consent once and held to the video's budget (`ai_budget.GuardedProvider`: it stops and asks before a request that could pass it) - the owner's decisions X7 and R18, no silent paid use. Call it on the window's thread (it may ask a question) and use the provider in a job. A refusal (the mode question cancelled, consent declined, no paid AI connected) is an ExtensionError whose sentence says nothing was sent. The host service is `video_provider(task)` |
| `api.providers.choose(task, provider_id, model="", endpoint="")` | model_providers | the extension's own model choice, kept by the app's settings |
| `api.providers.make(task="plan")` | model_providers | a Provider with `complete_json(system, prompt, schema)`; the app asks the owner's consent once for a paid provider (raises `ExtensionError` when declined), holds it to the open video's budget (the host's `budget_guard`: each request estimated and checked first, counted after; a host without it refuses paid use) and starts the local server when needed |
| `api.render.frame(project_dict, at_ms, out_png, height=270) -> Path` | render | Cutroom's renderer on a scratch copy (`media_engine.render_frame`) |
| `api.add_panel(key, title, factory) -> None` | panel | a lazy docked panel `ext_<id>_<key>` (WorkspaceManager.add_lazy_panel) with a Window menu toggle (`cutroom_command` `extension:<id>:panel:<key>`); shown in the Graphics workspace by default |
| `api.show_panel(key)` | panel | show and raise it |
| `api.import_media(paths) -> list[source id]` | media_import | the app's import (probe, content policy, Media Bin) |
| `api.run_job(work, done, failed=None, label="") -> None` | background_jobs | `work(cancel_event, progress)` on a worker thread (the app's Job); `done(result)` / `failed(message)` on the UI thread |
| `api.data_dir -> Path` | - | `<data>/extensions-data/<id>` (kept across updates, removed with the extension unless the owner keeps data) |
| `api.settings -> dict-like` (`get`, `set`, saved as JSON in data_dir) | - | the extension's own settings |
| `api.brand_kit() -> dict | None` | read_project | the open project's resolved Brand Kit |
| `api.selected_clip_ids() -> list[str]` | read_project | the timeline's selected clip ids (the current clip alone when nothing is multi-selected); `[]` without a selection or on a host without a timeline |
| `api.app_version -> str`, `api.api_version -> 2` | - | |
| `api.register_command(spec: dict)` - v2.1 (step 12) | command_layer | a command-layer command owned by the extension. `spec`: `id` (`"<prefix>.<verb>"`, the prefix being the manifest's `command_prefix` or the id with non-letters as `_`), `title`, `description`, `use_when`, `params` (list of `{"name", "type", "required", "description", "default", "choices", "minimum", "maximum"}`; types int, float, str, bool, list, dict, object, any), `result`, `reversible` (default true), `destructive` (default false), `goals` (Auto Edit goal tags), `handler(editor, **args)`, `example` (`{"fixture", "args", "expect": "change" / "same"}`, optional `"setup"`). The handler is installed as the Editor method `ext_<extension id with non-letters as _>_<verb>`, wrapped like a core command (history, execution log, listeners) and registered, so `command_layer.run` / `dry_run`, Auto Edit's plans, headless runs, recipes, the Self-Test's command check and the session's catalog treat it as one of the core's. Refused: a bad or foreign prefix, an id registered already (by Cutroom or another extension), a missing handler, a handler whose signature does not take the params. Gone (unregistered, the method deleted) when the extension is deactivated, disabled or removed. The catalog in docs/commands is written without extensions and never lists them |
| `api.register_fixture(name, factory)` - v2.1 (step 12) | command_layer | a command fixture for the examples, `factory() -> (editor, refs)`, named `<extension id>` or `<extension id>-<suffix>`; in `command_fixtures.FIXTURES` until the extension goes; a name in use is refused |
| `api.check_media(path) -> {"status", "score"}` - v2.1 (step 12) | media_import | the content policy's `check_file` (cached per file): status `"ok"` / `"held"` / `"blocked"` (a file the owner confirmed after a hold reads `"ok"`), score 0..1; a missing file is refused. A held or blocked file is never shown as a result |
| `api.asset_library` - v2.1 (step 12) | asset_library | the core asset library of the data folder: `search(query, kinds=None) -> list`, `add(path, kind, name="", tags=(), provenance=None) -> record` (kinds lut, image, icon, video, audio; provenance fields source, author, license, url, credit, licence_url, source_id, use), `get(asset_id) -> record`, `path(asset_id) -> Path`, `derive_image(asset_id, crop=None, size=None, name=None) -> record`, `recolor_icon(asset_id, color, size, name=None) -> record` (SVG), `recolor_image(asset_id, color, name=None) -> record` (a raster in one colour: brightness and transparency kept), `remove(asset_id)`. Each refusal of the library is an ExtensionError with its words |
| `api.secrets.get(name) -> str`, `api.secrets.set(name, value)`, `api.secrets.names() -> list` - v2.1 (step 12) | network | keys for the extension's own services, DPAPI-protected like the app's provider keys (`ai_providers._dpapi`), in `<data_dir>/secrets.json` (removed with the extension's data); names are short identifiers; `set(name, "")` removes; `get` of a name without a value is `""`; a PC where DPAPI fails raises ExtensionError with the reason |
| `api.playhead_ms -> int` - v2.1 (step 12) | read_project | where the owner is on the timeline (0 on a host without one); the frame there comes from `api.render.frame(project_dict, at_ms, out_png)` |
| `api.export(settings, out_path, progress=None, cancel=None) -> Path` - v2.2 (step 13) | render | the app's export of the open project through Export Media's own work (`main_window.export_work`: media_engine.render_project with the same options, the timeline In / Out window, the content policy's final check), on the calling thread - call it inside `api.run_job`'s work and hand on its `cancel_event` and `progress`. `settings`: `target` (a name of `export_dialog.EXPORT_TARGETS`) and / or `width` + `height` (even, 16 to 8192; none = the sequence's size), `quality` (an `EXPORT_PRESETS` name), `codec` (h264, hevc, prores4444, prores422hq, or a sound-only format of `SOUND_EXPORTS`), `fps` (an integer or a ratio "30000/1001"; default the sequence's), `fast` (default true; false is Export Media's Reference quality), `range` ("all" / "in-out"), `watermark` (the Brand Kit's, default false), `overwrite` (default false). The output's suffix must be the format's (.mp4, .mov, .mp3...); its folder is made. Refused with a sentence: an unknown setting, a bad value, an existing file without `overwrite`, an output over a source or the project file, an empty timeline, a cancel; a blocked export: the content policy's sentence, the file removed |
| `api.analyze_loudness(path) -> dict` - v2.2 (step 13) | render | media_engine.analyze_loudness (EBU R128): `{"integrated_lufs", "threshold_lufs", "loudness_range_lu", "peak_dbfs", "unit"}`; a missing file or one without sound is refused |
| `api.markers() -> [{"position_ms", "name", "color", "duration_ms", "comment"}]` - v2.2 (step 13; the last three since 12 November 2026, row 25) | read_project | the open sequence's markers by time (for chapters) |
| `api.sequence() -> {"name", "width", "height", "fps", "duration_ms", "in_ms", "out_ms"}` - v2.2 (step 13) | read_project | the open sequence's name, size, rate (a number, 29.97 for 30000/1001), length and In / Out window; `out_ms` is the length when no Out point is set; the project's own name is `api.project_snapshot().name` |
| `api.transcript(max_chars=6000) -> str` - v2.2 (step 13) | read_project | the timeline's transcript as Auto Edit reads it (`auto_plan.timeline_transcript`): one "[start-end] text" line per cue on timeline time, the start of a longer one; "" when no clip has a transcript |
| `api.caption_texts() -> [{"start_ms", "end_ms", "text"}]` - v2.2 (step 13) | read_project | the text clips of the caption tracks (tracks named "Captions...") by time (`subtitles.caption_track_cues`) |
| `api.spelling_flags(texts) -> [{"text", "wrong", "right"}]` - v2.2 (step 13) | read_project | the misspellings Vidu's memory knows (the owner's corrections, this project's included) in a list of texts (or one): one flag per text and misspelling, "wrong" as the text writes it, "right" as taught; Vidu's own matching (whole words, any case, the longest phrase first). `[]` on a host without Vidu (the Self-Test's) |
| `api.frame(at_ms, out_png, height=720) -> Path` - v2.2 (step 13) | render | one paused frame of the open project as a PNG (the thumbnail picker): `media_engine.render_frame` on the project's snapshot; a time past the end gives the last frame; `height` 16 to 4320 or None (the sequence's) |
| `api.open_url(url)` - v2.2 (step 13) | network | a web page (a platform's sign-in page) in the owner's browser (`QDesktopServices.openUrl`); http:// and https:// addresses only, anything else refused |
| `api.thumbnail_scores(count=6) -> [{"ms", "score", "why"}]` - v2.3 (step 14) | read_project | the open project's best thumbnail frames, best first and spaced apart (`vision.thumbnail_scores`, docs/PHASE_B_VISION.md section 1): the frame of the topmost picture at each sample point scored 0..1 on sharpness, exposure, a face of a good size near a third line and no motion blur, `ms` on timeline time, `why` a sentence ("Sharp, well exposed, a face near a third line."); `count` 1 to 24; `[]` when the timeline shows no picture from a file. The first call on new footage reads its frames (seconds per minute of video, cached by the file's content), so call it inside `api.run_job`'s work; the frame itself comes from `api.frame(ms, out_png)`. The host service is `thumbnail_scores(count)`; every host answers with `extensions.thumbnail_scores(project, store_or_data_dir, count)` (the window with its own vision caches, the Self-Test's with its run's) |
| `api.export_audits(project_id="", limit=20) -> list` - v2.5 (plan v2 B11) | read_project | the export audit's records (`export_audit.AuditLog`, `<data>/export_audits.jsonl`), newest first, of one video when `project_id` is given: `{"id", "time", "project_id", "project", "file", "source", "status", "found", "repaired", "left", "error"}` and, when the owner kept a failing export anyway (decision R21), its `"override"` (`{"by", "time", "ids"}`); read-only; `limit` 1 to 200. The Publishing extension shows the override in its final approval |
| `api.skills.install(folder) -> dict`, `api.skills.remove(skill_id)`, `api.skills.list() -> list` - v2.4 (step 15) | skills | the owner's skill library (`skills.SkillStore`, docs/PHASE_C_SKILLS.md section 1) through the host's `skill_store()`: `list()` gives every installed skill, Cutroom's own first, then by name, as `{"id", "name", "description", "goals", "languages", "version", "author", "enabled", "first_party", "mine"}`; `install(folder)` installs a skill folder or a `.zip` of one, on, through the store's own checks (the format, no code - no .py / .exe / .dll / .js or other program file -, no file over 2 MB, every required, preferred and example command registered, no permission granted) and gives the installed skill as `list()` does; `remove(skill_id)` removes a skill. An extension replaces and removes only what it installed itself and nobody changed since (`mine`): its data folder keeps each such skill's id with the hash of its files (`skills.json`), so a skill the owner edited, or removed and installed again, is the owner's; installing it again replaces it and keeps the owner's on / off choice. Refused with a sentence: what the store's checks refuse, a skill whose id is installed already and not the extension's (the owner's or Cutroom's own), the removal of a skill that is not the extension's (the owner removes those in the Skills panel), a path that is no folder or `.zip`. The skills an extension installed stay when it is removed. After a change the host's `skills_changed()` (when it has one) shows the library again |

Errors: every call raises `ExtensionError` (a `ValueError`) with a message safe to show; an exception inside a
command or `activate` disables the extension for the session and shows the reason, as in v1.

## 3. Host side (main_window)

`ExtensionManager(directory, host)`; the host provides `project_copy()`, `apply_edit(op)`, `show_status(text)` (v1)
and now `editor`, `data_dir`, `workspaces` (panels), `auto_edit.settings` (providers, consent), `import_paths(paths)`,
`start_background(work, done, failed, label)`, `brand_kit_payload()`, `selected_clip_ids()`, since v2.1 (step
12) `check_media(path)` (the content policy's `check_file`), `asset_library()` (the data folder's AssetLibrary) and
`playhead_ms()`, and since v2.2 (step 13) `export_project(values, out_path, progress, cancel)` (Export Media's
values: quality, width, height, fps, codec, range, reference, watermark, overwrite; the window's runs the module
function `export_work` that Export Media's job runs too), `markers()`, `sequence_shape()`,
`transcript_text(max_chars)`, `caption_texts()`, `spelling_flags(texts)`, `frame_at(at_ms, out_png, height)` and
`open_url(url)`, since v2.3 (step 14) `thumbnail_scores(count)`, and since v2.4 (step 15) `skill_store()` (the data
folder's `skills.SkillStore`, the one the Skills panel and the planner read; the Self-Test's host gives its run's own)
and, optionally, `skills_changed()` (the window shows the Skills panel's list again), and since v2.5 (plan v2 B11) `video_provider(task)` (api.providers.for_video: the provider for the open video's AI mode and budget, asked on the window's thread) and `budget_guard(provider, provider_id, model, task)` (api.providers.make: a paid provider held to the open video's budget). The project reads share one
rule for every host (`extensions.project_markers`, `sequence_shape`, `transcript_text`, `caption_texts`,
`spelling_flags`; the skill library's list: `extensions.skill_rows`). An extension may call the v2.2 services from its background
job: the window makes every read of the open project (and the export's snapshot and checks) on its own thread while
the job waits - a cancel stops the wait - and renders on the job's. The Self-Test's host answers them headlessly from
its fixture (export and frames with real stand-in media into the extension's data folder inside the run's folder; no
spelling flags; a URL is recorded, no browser opens). The manager adds a panel through `workspaces.add_lazy_panel`,
checks `cutroom_versions` at install
and activation, and exposes the permission texts (`extensions.PERMISSIONS`). An extension's command-layer commands
live on the `project.Editor` class while the extension is active (`InstalledExtension.command_ids` lists them);
the Self-Test's extensions part runs `check_command` on each of them before the extension's menu commands.

## 4. Packaging and the Self-Test

An extension is a folder (or a `.zip` of it) with the manifest at its root; `extensions/<name>/` in the repository
holds the first-party ones (own `VERSION`, `README.md`, `CHANGELOG.md`, `tests/`). `build_template_studio.py`
builds `dist/CutroomTemplateStudio-<version>.zip` and, with Inno Setup, `CutroomTemplateStudio-Setup-<version>.exe`
(installer/template-studio.iss: finds Cutroom's data folder and copies the package into `extensions/`). The
Self-Test's extensions part installs the first-party packages into its own temporary data folder, runs each
`self_check`, each registered command (as "no-crash" steps) and the removal, and reports per extension.
