# Phase C: expertise - skills and sub-agents (order of work step 15)

The contract the implementers build against, written before the code (the owner's addendum r3 sections 2.3 and
2.5; the roadmap's gate: **skill-on and multi-agent output preferred by the owner in A/B tests on golden tasks,
within the time budget**). The owner's preference is the owner's to give: Cutroom prepares the A/B pairs and an
automatic proxy score so the owner judges a short list, not hours of footage.

## 1. The skill format (skills.py, core)

A skill is a folder (or a .zip of one):

```
<skill id>/
  skill.json      {"id", "name", "description", "goals": [...], "languages": [...], "version",
                   "cutroom_versions", "requires": [command ids], "use_when": "...", "author"}
  SKILL.md        when to use, the instructions, Do and Don't rules (plain Markdown; at most 12 000 characters)
  examples/       optional approved example plans (*.json: {"goal", "summary", "steps"} - checked against the
                  registered commands when the skill is installed)
  recipes/        optional recipes (recipes.py format)
  templates/      optional template format v2 files (installed into the core library with the skill)
  prefer.json     optional command preferences: {"prefer": [command ids], "avoid": [command ids]}
```

- Safety: a skill contains no code (any .py / .exe / .dll / .js file, or a file over 2 MB, refuses the install), it
  cannot grant permissions, and its text guides the planner only within the registered commands (`requires` must
  name registered commands; an example step with an unknown command refuses the install).
- `SkillStore(data_dir)`: `<data>/skills/<id>/` and `<data>/skills/state.json` (on / off per skill, the owner's
  choice); `install(folder_or_zip)`, `remove(id)`, `list()`, `get(id)`, `set_enabled(id, on)`, `export_zip(id, path)`,
  `first_party()` (the bundled skills under `skills/` of the repository or the installed app, installed on first
  start, never overwriting an edited copy).
- Progressive loading (`skills.for_plan(goal, store, *, budget_chars)`): the planner first sees only the names and
  descriptions of the enabled skills whose goals include the goal (a short list in the prompt's stable part), and the
  full SKILL.md, examples and preferences only of the skill(s) that fit the goal - at most two, within
  `budget_chars` (8 000 for a local model, 24 000 otherwise), chosen by goal match, then the project's language
  (transcript script), then the owner's last choice.
- `skill.*` commands with examples on a "skills" fixture: `skill.list`, `skill.enable`, `skill.disable`
  (`expect: same`; they change the store, not the project), registered like Vidu's rule.* commands.
- Learn can export a style profile as a skill (`skills.from_style_profile(profile) -> folder`).
- Extension API v2: the permission "skills" made real - `api.skills.install(folder)` / `remove(id)` / `list()`.

## 2. The five first-party skills (skills/<id>/ in the repository; bundled by build_installer)

| Skill | Goals | What it teaches (SKILL.md: when, instructions, Do / Don't) |
| --- | --- | --- |
| `documentary-storytelling` | documentary, polish | structure (hook, context, turning points, resolution) as chapters; lower thirds for people on first appearance; B-roll on narration; music under narration ducked; titles at act changes |
| `viral-shorts-hooks` | shorts, daily_short | the first 3 s are the hook (the most surprising line first); cut every pause; word-pop captions; punch-in zooms on emphasis; under 60 s; a loop-friendly ending |
| `bayan-etiquette` | clean_talk, polish, documentary | never cut recitation or a quotation; keep meaningful pauses after a verse; no music under recitation; respectful graphics (no zoom, no pop on Quran text); honorifics spelt fully |
| `urdu-caption-style` | captions | Urdu spelling from memory; Nastaliq font; line breaks at phrase boundaries, right-to-left; at most 2 lines and 42 characters; Arabic quotations in their own caption |
| `podcast-multicam` | podcast (new goal key accepted by Auto Edit's GOALS) | switch angles on speaker changes (speaker labels), wide shot every 30-60 s, no cut shorter than 2 s, both voices' levels matched |

Each has examples/ with one approved plan on a golden task and a prefer.json. The "podcast" goal is added to
auto_plan.GOALS (title, task text, command tags) with its commands.

## 3. Sub-agents (agent_runtime roles)

- Roles on the shared runtime (`agent_runtime.ROLES`): Director, Editor, Captions, Graphics, Audio, Critic. Each role
  = instructions (a short system text), a command subset (by catalog tags: Editor - cuts / structure; Captions -
  captions / text; Graphics - templates / titles / B-roll / zooms; Audio - audio / music / ducking) and the context
  it needs (the transcript for Editor and Captions; graphic boxes and faces for Graphics; levels for Audio).
- `agent_runtime.run_team(provider, project, goal, ctx, *, roles=None, providers=None, limits=...) -> (Plan,
  Trace)`: the Director chooses the skills and the roles for the goal (a schema-held answer: roles and a one-line
  brief each); the roles plan independently (in parallel when their providers differ; one at a time on one local
  model - the same server, different instructions); their steps merge through the validator in a fixed order
  (Editor, Audio, Captions, Graphics: structure first); conflicts (two steps on the same clip and time) are resolved
  by fixed priorities - protected ranges and the owner's memories always win, then the Director's role order; the
  Critic is the existing self-check loop (Phase B). Every role's request, answer and the merge are in the trace.
- Settings: `AISettings.choice("role:<name>")` can assign a stronger provider to a heavier role; default: every role
  uses the plan provider. Auto Edit's panel gains a "Team" switch (single planner / team; default: team on a paid
  provider, single on a local model below 16 GB - question 36).
- Limits: the team's time budget is the single run's (Limits by provider) - the roles share it.

## 4. The A/B harness (benchmarks/phase_c_ab.py)

For each first-party skill: its golden tasks (the critic gate's media, plus a podcast pair), a run with the skill
on and one with it off, with a scripted model (deterministic, so the A/B shows what the skill's text changes in the
prompt and the plan's checks - the real models' A/B is the owner's) and, when a model is available on the PC or a
key is set, with that model. For the team: single planner vs team on the same tasks. Output: a folder of pairs
(each: the two plans as text, the critic's findings, the proxy scores - findings left, steps, time - and a still
from each render) and benchmarks/phase_c_ab.json; a "Compare" page in the Learn panel (or a dialog) shows the pairs
and records the owner's choice per pair (A / B / same) in <data>/ab_choices.json. The gate is met when the owner
has chosen and prefers skill-on / team on most pairs; until then the step is "built, waiting for the owner's A/B".

## 5. The Skills panel and the Self-Test

- The Skills panel (library_panels.SkillsPanel replaced): the installed skills with name, description, goals,
  languages and an on / off switch; Install... (folder or .zip), Export..., Remove, and "Open SKILL.md"; the
  first-party ones marked as such.
- The Self-Test: a "skills" part - every installed skill validates (format, no code, commands registered), its
  examples dry-run on their fixture, progressive loading stays within the budget; the team on a scripted model runs
  one goal end to end.

## 6. Questions (QUESTIONS/OPEN.md 35-37, defaults in use)

35. Skills on by default: the five first-party skills are installed and on; each can be switched off. Default: on.
36. The team on a local model: a team multiplies the requests (the Director plus up to four roles): on the owner's
    laptop it would take several times as long as one plan. Default: single planner on local models below 16 GB,
    team with a paid model or a GPU PC; the switch is in the Auto Edit panel.
37. The A/B: Cutroom prepares the pairs and the proxy scores; the owner chooses. Default: the gate waits for the
    owner's choices, the rest of the work goes on.
