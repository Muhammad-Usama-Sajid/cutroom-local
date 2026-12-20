# AI Template Studio (Cutroom Local extension)

Turns a plain-language description into an editable, reusable animation template that is 100 % in sync with the
editor. Example: "steps 1-4 on a wave curve over a gradient; at each step an image pops up with text below and the
camera moves forward." The template is saved in Cutroom's own template format (docs/TEMPLATE_FORMAT_V2.md), so it
stays usable after the extension is disabled or removed, and the Auto Edit planner can insert and fill it.

Component: **extension** (`extensions/template-studio`, its own version in `VERSION`). It talks to Cutroom only
through Extension API v2 (docs/EXTENSION_API_V2.md) and the command layer; it never imports editor internals.

## What it does

The panel ("Template Studio" in the Window menu; shown in the Graphics workspace) has four ways to make a template:

1. **Generate** with any connected model (Cutroom's local model, Ollama, LM Studio, or a paid provider such as
   Claude, OpenAI or Gemini). The model gets the format specification, two finished examples, your description,
   the sequence's aspect and size and the Brand Kit's roles, and must answer with one template.json. Cutroom
   validates the answer; every problem goes back to the model, as one list, for up to three correction rounds.
2. **Copy Prompt** for users with only a free chatbot: one button copies the same prompt (specification, two
   examples, your description, the answer rules). Paste it into ChatGPT, Claude or Gemini, save the answer as a
   .json file and use **Upload Answer...**: the file is validated and previewed like a generated one.
3. **Lottie import** (After Effects): a future update of this extension (owner's request 72). The converter for
   After Effects / Premiere Pro templates is deferred and not built.
4. **Save Selection as Template...**: the selected layers of the sequence become a template, with parameters
   declared for each text layer's text, colour and font, each shape's colour, each image (bundled as an asset) and
   the duration. One selected nested composition (a motion title, a template instance) gives its inner project.

**Approval loop.** Validate -> render the preview with Cutroom's own renderer (the middle frame of an instance
with the default values) -> read the log -> give feedback in words (**Refine** sends the current template and your
words for a whole corrected template) -> edit the name and the "use when" text -> **Approve and Save**. Only an
approved, valid template enters the library; tick "Insert into the sequence after saving" to place an instance at
the playhead (`template.insert`, one undo).

**Instances.** Placing a template creates an instance with that video's values; the template in the library never
changes. Instance parameters appear in Picture and Motion like any other property (the core's Template section).

**Safety.** Templates are data, never code. A file over 2 MB or with a key the format does not know is refused
before the core sees it. Nothing leaves the PC except through the app's own model providers, which ask your
consent once for a paid provider; Copy Prompt only writes to the clipboard.

**Phase B (not yet).** With a vision model connected, the studio will look at its own preview and fix visible
problems before showing it (addendum r3). `studio.Studio.vision_review` is that slot: a no-op today.

## Settings

- **Model.** The chooser in the panel lists Cutroom's providers and stored keys (Auto Edit > Model Settings). The
  choice is Template Studio's own (task key `template-studio`): Auto Edit keeps its own choice.
- **Install check.** The Self-Test runs the extension's `self_check`: it generates one template from the built-in
  example, saves it, reads it back and deletes it, without starting any model. To make the check ask the
  configured local model instead, set `"self_check_uses_model": true` in
  `%LOCALAPPDATA%\Cutroom Local\extensions-data\template-studio\settings.json`. A provider that leaves the PC is
  never used by the check.
- Previews are written under `extensions-data\template-studio\previews`.

## Installing

- **Installer:** `CutroomTemplateStudio-Setup-<version>.exe` finds Cutroom Local and copies the package into
  `%LOCALAPPDATA%\Cutroom Local\extensions\template-studio`. Then start Cutroom and enable it once in
  Extensions > Manage Extensions. Uninstall (Windows Apps, or the uninstaller) removes that folder and nothing else.
- **Zip:** `CutroomTemplateStudio-<version>.zip` through Extensions > Manage Extensions > Install (folder or zip).
  The install dialog lists the permissions: commands, read_project, edit_project, templates, model_providers,
  render, panel, background_jobs.
- The extension declares the Cutroom versions it supports (`cutroom_versions` in extension.json). Cutroom checks
  this at install and at start-up and explains a mismatch.

## Building

    .\.venv\Scripts\python.exe build_template_studio.py [--no-installer]

Makes `dist/CutroomTemplateStudio-<version>.zip` (the package without tests and compiled files; no PyInstaller:
the extension is plain Python files) and, when Inno Setup's ISCC.exe is installed, compiles
`installer/template-studio.iss` into `dist/CutroomTemplateStudio-Setup-<version>.exe`. The version comes from
`VERSION` and must match `extension.json`. Copy both files to the backup folder with the app's installer.

## Tests

From the repository root (the install tests need the editor's `extensions.py`, `template_format.py` and
`ai_providers.py`; the studio tests use a stand-in `api` object):

    $env:QT_QPA_PLATFORM='offscreen'
    .\.venv\Scripts\python.exe -B -m unittest discover -s extensions/template-studio/tests -t extensions/template-studio

The top level is the package folder: the repository root holds both the app's `extensions.py` module and the
`extensions/` folder, so a test module named `extensions.template-studio.tests...` cannot be imported from the root.

## Files

| File | What |
| --- | --- |
| `extension.json` | The manifest: id, version, api_version 2, cutroom_versions, permissions, self_check |
| `main.py` | `activate(api)`: the panel and the two commands; `self_check(api)` |
| `studio.py` | The logic (no Qt): prompts, schema, tolerant parsing, correction rounds, refine, upload, selection, preview, approve, self check |
| `panel.py` | The PySide6 panel; long work through `api.run_job` |
| `tests/` | `test_studio.py` (scripted provider, stand-in api), `test_install.py` (ExtensionManager) |
