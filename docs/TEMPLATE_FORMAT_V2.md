# Cutroom template format, version 2 (core-owned; order of work step 11)

The owner's Continue Build Instructions, section 4: a template is **data** the core owns and validates; the AI
Template Studio extension (and any model, chatbot or person) only produces this format. Templates are built from the
existing motion system (an embedded project: layers, shapes, paths, text, images, keyframes, easing, masks), declare
their **parameters**, carry their fonts and assets, and stay usable when the extension is gone. A template never
contains code.

## 1. The file

A template is a folder `<data>/templates/<id>/` holding `template.json`, `assets/` (images), `fonts/` (font files
with their licence texts) and `preview.png`; a `.zip` of that folder is the exchange form (Templates panel: Import /
Export). `template.json`:

```json
{
  "format": "cutroom-template",
  "version": 2,
  "id": "tpl-3f9a1c2b7d4e",
  "name": "Numbered steps on a line",
  "use_when": "Explaining a process as numbered steps; each step has a short label and a picture.",
  "tags": ["steps", "explainer", "documentary"],
  "aspects": ["16:9", "9:16"],
  "duration_ms": 6000,
  "parameters": [
    {"key": "title", "kind": "text", "label": "Title", "default": "How it works", "max_length": 80,
     "targets": [{"layer": "Title", "property": "text"}]},
    {"key": "accent", "kind": "color", "label": "Accent colour", "default": "#2358a8", "brand_role": "accent",
     "targets": [{"layer": "Line", "property": "color"}, {"layer": "Title", "property": "color"}]},
    {"key": "logo", "kind": "image", "label": "Logo", "default": "", "brand_role": "logo",
     "targets": [{"layer": "Logo", "property": "path"}]},
    {"key": "size", "kind": "number", "label": "Title size", "default": 64, "min": 8, "max": 400,
     "targets": [{"layer": "Title", "property": "font_size"}]},
    {"key": "font", "kind": "font", "label": "Font", "default": "Segoe UI", "brand_role": "heading",
     "targets": [{"layer": "Title", "property": "font_family"}]},
    {"key": "length", "kind": "duration", "label": "Duration", "default": 6000, "min": 2000, "max": 60000},
    {"key": "steps", "kind": "repeater", "label": "Steps", "min_items": 1, "max_items": 12,
     "group": "Step", "spacing_ms": 1200, "offset": {"x": 320, "y": 0},
     "item": [
       {"key": "label", "kind": "text", "label": "Step text", "default": "Step", "max_length": 40,
        "targets": [{"layer": "Step text", "property": "text"}]},
       {"key": "picture", "kind": "image", "label": "Picture", "default": "",
        "targets": [{"layer": "Step picture", "property": "path"}]}
     ],
     "default": [{"label": "Record", "picture": ""}, {"label": "Cut", "picture": ""}, {"label": "Publish", "picture": ""}]}
  ],
  "composition": { "...": "Project.to_dict() of the inner project, authored at aspects[0]" },
  "variants": { "9:16": { "...": "an optional inner project for another aspect" } },
  "assets": {"logo.png": {"sha256": "..."}},
  "fonts": {"Noto Nastaliq Urdu": {"file": "NotoNastaliqUrdu-Regular.ttf", "licence": "OFL.txt"}},
  "preview": "preview.png",
  "author": "Template Studio 0.1.0", "source": "generated",
  "created": "2026-11-06 22:10:00", "updated": "2026-11-06 22:10:00"
}
```

Rules the validator enforces (every problem is reported, as one list, so a model can fix them all at once):

- `format` is `cutroom-template`, `version` is 2; `id` matches `tpl-[0-9a-f]{12}` (assigned at save when missing);
  `name` 1-80 visible characters; `use_when` 1-400 characters (what the template is for, in plain words: the Auto
  Edit planner reads it); `tags` at most 12 short words; `aspects` a nonempty subset of `16:9`, `9:16`, `1:1`, `4:5`;
  `duration_ms` 500-600000; `author`, `source` (`generated`, `prompt`, `selection`, `import`) short text.
- `composition` is a valid inner project (`composition_data.checked_project`), authored for `aspects[0]` (its width
  and height match that aspect's shape); it has at least one clip; every layer a target names exists **by source
  name** and names used as targets are unique in the composition; `variants` map other listed aspects to inner
  projects with the same layer names.
- `parameters`: 0-40 entries; keys `[a-z][a-z0-9_]{0,31}`, unique; kinds `text` (default a string, `max_length`
  1-2000), `color` (`#rrggbb`), `image` (default "" or a file in `assets/`), `number` (`min` <= `default` <= `max`,
  optional `step`), `font` (a family name; a bundled font file is listed in `fonts` when the template brings it),
  `duration` (`min`/`max` in ms; at most one, it sets the instance length), `repeater` (an `item` list of the
  non-repeater kinds, `min_items` 1-50, `max_items` <= 50, `group`: the name of the prototype layer group in the
  composition whose child layers the item targets name; `spacing_ms` >= 0 and `offset` {x, y} in px say how each
  further item is shifted in time and position; `default` a list of item value objects).
- Targets: `{"layer": "<source name>", "property": ...}` with properties `text`, `color`, `background`,
  `stroke_color`, `gradient_color`, `font_family`, `font_size`, `bold`, `italic`, `x`, `y`, `width`, `height`,
  `letter_spacing` on text / shape graphics, and `path` on an Image source; the property must suit the kind
  (`text` -> `text`; `color` -> colour properties; `image` -> `path`; `number` -> numeric properties; `font` ->
  `font_family`). A parameter may have no targets (a `duration`, or a value the repeater uses).
- `brand_role` (optional): `primary`, `accent`, `background`, `text`, `caption_highlight` for colours; `heading`,
  `body`, `caption` for fonts; `logo` for images. Inserting a template in a project with a Brand Kit fills those
  parameters from the kit (addendum r3 section 6.3); the values stay editable.
- Assets and fonts: files inside the folder only (no absolute paths, no `..`); images up to 20 MB each, 100 MB per
  template; fonts need a licence text.
- Size: `template.json` at most 2 MB; a repeater instance may not exceed 400 layers.

## 2. The module `template_format.py` (core)

```
FORMAT = "cutroom-template"; VERSION = 2
ASPECTS = ("16:9", "9:16", "1:1", "4:5"); PARAMETER_KINDS; TARGET_PROPERTIES; BRAND_ROLES
class TemplateError(ValueError)                      # message = every problem, one per line
problems(template: dict) -> list[str]                # [] when valid
validate(template: dict) -> dict                     # a normalized copy, or TemplateError
defaults(template: dict) -> dict                     # {key: default} (repeaters: the default item list)
check_values(template, values) -> dict               # coerced and range-checked values (unknown keys refused)
bind_brand_kit(template, values, kit: dict) -> dict  # parameters with a brand_role filled from a resolved kit
instantiate(template, values, aspect="") -> dict     # the inner project (plain dict) for the instance: the
                                                     # aspect's composition (or the authored one fitted), values
                                                     # applied to their targets, repeater groups expanded, the
                                                     # duration applied as template_fields does (intro keys stay,
                                                     # outro keys move)
instance_record(template, values) -> dict            # {"id", "version", "values"}: stored on Graphic.template
prompt_text(templates: list[dict]) -> str            # for the Auto Edit planner: id, name, use_when, parameters
FORMAT_SPEC: str                                     # this specification in the words a model needs
EXAMPLES: list[dict]                                 # two finished templates (a lower third; numbered steps
                                                     # with a repeater), valid, used by tests and Copy Prompt
example_template(name) -> dict
render_preview(template, values, out_png, *, aspect="", at_ms=None, height=270) -> Path   # Cutroom's own renderer
class TemplateStore(folder):
    list() -> list[dict]        # summaries {id, name, use_when, tags, aspects, duration_ms, parameters (key,
                                # kind, label, default), preview (path or ""), updated}
    get(id) -> dict             # the full template (assets/fonts resolved to absolute paths in a copy)
    save(template, *, assets: dict[str, Path] | None = None, fonts: dict[str, tuple[Path, Path]] | None = None,
         preview: Path | None = None) -> str   # validates, assigns the id, copies files in, writes atomically;
                                               # renders preview.png itself when none is given
    delete(id) -> None; folder(id) -> Path
    export_zip(id, path) -> Path; import_zip(path) -> str   # safe extraction (no traversal, size limits)
```

`effects.Graphic` gets a new field `template: dict | None = None` (an instance's record; `None` for everything
else; older files load unchanged). `Editor.template_store` is a class attribute set by the window and the CLI
(like `Editor.vidu_default`), with a `templates` fixture for the command examples.

## 3. Commands (registered, with test examples, so Auto Edit and the Self-Test see them)

| Command | Editor method | What |
| --- | --- | --- |
| `template.insert` | `insert_template(template_id, values=None, start_ms=None, track_id=None, aspect="")` | An instance clip (a composition with `Graphic.template`) on a new track at the playhead or `start_ms`; values = defaults, the Brand Kit's roles, then `values`. Returns the clip id. One undo. |
| `template.values` | `set_template_values(clip_id, values)` | Re-instantiates the clip's composition from the library template with the new values (partial values merge with the instance's). Refused with a clear message when the template left the library. One undo. |
| `template.save` | `save_template(template, assets=None)` | Into the library (its own data, no history step; expect "same"). Returns the id. |
| `template.delete` | `delete_template(template_id)` | Instances stay editable compositions. |
| `template.list` | `list_templates()` | Ids in the library (read-only). |

The Auto Edit planner: `auto_plan.build_prompt` adds `template_format.prompt_text(...)` for goals tagged
`graphics`, `captions`, `shorts`, `documentary`; `template.insert` belongs to those goals; `template.save`,
`template.delete` and `template.values`... `template.values` is allowed, the other two are `NOT_FOR_MODELS`.

## 4. In the window

- Templates panel (library_panels.TemplatesPanel): a "Library templates" group with each v2 template (name, use_when
  as tooltip, preview thumbnail), Insert at Playhead, Export..., Import..., Delete. A new library starts with the
  two built-in examples (`TemplateStore.seed_examples`, once per data folder; a deleted example stays deleted); their
  thumbnails are rendered the first time the panel lists the library (`ensure_previews`).
- Picture and Motion for a composition clip with `Graphic.template`: a "Template" section (`template_panel.py`:
  `TemplateValuesWidget`) with one control per parameter (text box, colour button, file chooser, number spin, font
  box, duration spin, repeater rows with add / remove); every change runs `template.values` (one undo each).
- Save Selection as Template (exists as a motion title) gains the parameter declaration: each text layer's text,
  colour and font, each shape's colour, each image, the duration become parameters with the layer's name as key.

## 5. Instances

Placing a template creates an instance with that video's values; the template in the library never changes. An
instance is an ordinary editable composition (double-click opens its layers as before); editing its layers by hand
and then changing a template value re-instantiates from the template (the hand edits are lost: the panel says so).
