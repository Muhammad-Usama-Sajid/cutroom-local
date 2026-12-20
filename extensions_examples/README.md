# Cutroom Local extensions (API version 1)

An extension is a folder with `extension.json` and a Python entry file that
defines `activate(api)`. Install: **Extensions > Manage Extensions > Install
from Folder…** (or a `.zip` of the folder). The app shows the requested
permissions and asks for trust before installing; extensions run with your
user permissions, so install only trusted code.

Manifest fields: `id` (folder name; lowercase letters, digits, `.`, `_`, `-`),
`name`, `version`, `api_version` (1), `entry` (`.py` inside the folder),
`author`, `description`, `permissions` (any of `commands`, `read_project`,
`edit_project`).

API v1 (`api` passed to `activate`):

| Call | Permission | Effect |
| --- | --- | --- |
| `api.add_command(title, callback, shortcut=None)` | commands | Adds "Name: title" to the Extensions menu |
| `api.project_snapshot()` | read_project | Returns a private copy of the open project |
| `api.edit(lambda editor: ...)` | edit_project | Runs editor operations as ONE undoable change |
| `api.show_status(text)` | — | Status-bar message |
| `api.log` | — | A logger written to the app log |

Errors in `activate` or a command are caught, logged, shown in the manager and
disable the extension for the session; the app keeps running. Example:
`marker-tools/`.

## API version 2

A v1 manifest installs and runs unchanged. A v2 manifest (`"api_version": 2`)
must declare `cutroom_versions`, the Cutroom versions it supports, as
comparisons on the app version (`">=0.5.0,<0.7"`; `>=`, `>`, `<=`, `<`, `==`).
Cutroom checks it at install (refused with the reason) and at start-up (the
extension is not activated; Manage Extensions shows "needs Cutroom 0.5.0 to
0.6.x, this is 0.7.0"). `"self_check": true` says the entry defines
`self_check(api) -> {"ok": bool, "detail" | "error": str}`, which the
Self-Test runs (`ExtensionManager.run_self_check(id)`).

Permissions (v1's three, plus): `templates`, `model_providers`, `render`,
`panel`, `media_import`, `background_jobs`, `network` (declares that the
extension talks to the internet; shown on the permissions screen),
`publishing` and `skills` (reserved). The install dialog and Manage Extensions
list every declared permission with what it allows. v2 permissions need
`api_version` 2.

All v1 calls, and:

| Call | Permission | Effect |
| --- | --- | --- |
| `api.run_command(command_id, args) -> result` | edit_project | One registered command through the command layer (source `extension:<id>`), validated, logged, one undo step; a refusal raises `ExtensionError` |
| `api.dry_run(command_id, args) -> dict` | read_project | `command_layer.dry_run` on a copy: `{"ok", "changes", "summary"}` |
| `api.templates.validate(t)`, `.save(t, assets=None, fonts=None, preview=None) -> id`, `.list()`, `.get(id)`, `.delete(id)`, `.instantiate(t_or_id, values, aspect="")`, `.format_spec()`, `.examples()` | templates | The core template library (`template_format`, `Editor.template_store`) |
| `api.providers.list() -> [{"id", "title", "leaves_pc", "configured"}]` | model_providers | The app's model providers |
| `api.providers.choice(task="plan")`, `.choose(task, provider_id, model="", endpoint="")` | model_providers | The app's choice per task; `"plan"` is Auto Edit's own; use your extension's id as the task for your own choice (unset: Cutroom's local model) |
| `api.providers.make(task="plan") -> Provider` | model_providers | `complete_json(system, prompt, schema)`; a paid provider asks the owner once through the app (declined: `ExtensionError`) and is held to the open video's budget (over it: stopped, nothing sent); the local model's server starts with the first completion |
| `api.render.frame(project_dict, at_ms, out_png, height=270) -> Path` | render | Cutroom's renderer on a scratch copy |
| `api.add_panel(key, title, factory)` | panel | A lazy docked panel `ext_<id>_<key>` with a Window menu toggle; in the Graphics workspace by default |
| `api.show_panel(key)` | panel | Show and raise it |
| `api.import_media(paths) -> [source id]` | media_import | The app's import (probe, content policy, Media Bin); a blocked file refuses the whole call |
| `api.run_job(work, done, failed=None, label="")` | background_jobs | `work(cancel_event, progress)` on a worker thread; `done(result)` / `failed(message)` on the UI thread |
| `api.data_dir -> Path` | — | `<data>/extensions-data/<id>`: kept across updates, removed with the extension unless the owner keeps its data |
| `api.settings` | — | `get(key, default)`, `set(key, value)`: JSON in `data_dir/settings.json` |
| `api.brand_kit() -> dict \| None` | read_project | The open project's resolved Brand Kit |
| `api.app_version -> str`, `api.api_version -> int` | — | |

Every call raises `ExtensionError` (a `ValueError`) with words safe to show.
Example: `panel-demo/` (a panel with a button that runs `marker.add`, a
background job, a `self_check`).
