# Phase B: seeing - vision, the frame sampler and the self-checking critic (order of work step 14)

The contract the implementers build against, written before the code (the owner's addendum r3 sections 2.1 and
2.2; the roadmap's gate: **the critic finds and fixes at least 90 % of seeded defects in golden tasks within
budgets**). Vision improves results but never blocks a workflow: without a vision model the existing detectors
(faces with YuNet, the person mask, scene cuts) do the work, and everything here runs on a PC with no model at all.

## 1. vision.py (core): the frame sampler, the caches, the face map

```
key = content_key(path)                      # sha256 of size + first and last MiB (as ContentPolicy.key): the cache key
VisionStore(data_dir)                        # <data>/vision/: frames/<key>/<ms>.jpg, faces/<key>.json,
                                             # shots/<key>.json, scenes/<key>.json (descriptions), thumbs/<key>.json
store.shots(path, cancel=None) -> [ms]       # planner.scene_changes, cached per key
store.frames(path, times_ms, height=360, cancel=None) -> [Path]   # one FFmpeg call per batch, JPEG, cached
sample_points(project) -> [SamplePoint]      # SamplePoint(clip_id, path, source_ms, timeline_ms, reason)
                                             # reason: "shot" (a shot boundary inside the clip), "cut" (100 ms after the
                                             # clip's start and before its end), "graphic" (the middle of every caption /
                                             # title / graphic clip over it), "steady" (every 4 s in a long shot);
                                             # at most MAX_POINTS (400) per project, the ones nearest graphics first
store.faces(path, times_ms, cancel=None) -> {ms: [(x, y, w, h, score)]}   # source pixels; tracking's YuNet on
                                             # the sampled frames (no model: {} and available() False - never raises)
face_boxes(project, store, at_ms) -> [(x, y, w, h)]   # canvas pixels of the faces visible at a timeline time:
                                             # the topmost visible video clip's faces through its fit to the canvas
                                             # and its static Transform (scale, position; rotation ignored)
graphic_boxes(project, at_ms) -> [(clip_id, (x, y, w, h), role)]   # canvas boxes of the text / graphic clips shown
                                             # at a time (role "caption", "title", "graphic")
frame_luma(project, at_ms, store) -> float   # the mean luma 0..255 of the picture UNDER the graphics at a time
                                             # (the timeline rendered without graphic tracks, small, cached by the
                                             # project's visual identity); black < 16
thumbnail_scores(project, store, count=6) -> [{"ms", "score", "why"}]   # sharpness (Laplacian variance),
                                             # exposure, a face of a good size near a third line, no motion blur; a
                                             # vision model's opinion added when one is set (section 2)
observe(project, store, changed=None) -> Observations   # what the critic sees, only on changed ranges when given:
                                             # faces per sampled time, graphic boxes, black under graphics, the
                                             # scene descriptions available; pauses while playback runs (an event)
```

Everything is cached by content key and project identity; nothing runs during playback (`store.paused` event the
window sets while it plays); a cancel event stops every loop. The window's background analysis fills the caches
for the open project after an import (low priority), like the speech analysis.

## 2. Vision models (ai_providers, ai_local)

- `Provider.supports_images` and `Provider.complete_json(system, prompt, schema, images=None, ...)`: `images` a list
  of JPEG paths (at most 8, each at most 1024 px). Claude (image content blocks, base64), Gemini (inline_data),
  OpenAI-compatible (image_url data URIs: OpenAI, LM Studio, Cutroom's llama.cpp server with an mmproj), Ollama
  (`images` on the message). A provider or model that cannot see refuses with a sentence.
- A vision task in AISettings (`choice("vision")`), chosen in Model Settings beside "plan"; the default by hardware
  tier (`ai_local.pc_check`): no vision model on a PC under 12 GB or without a graphics card (the detectors do the
  work), Qwen3-VL 2B on 12-16 GB, Qwen3-VL 4B above, a paid model when the owner chose one. `WHAT_LEAVES` gains
  "frames": the notice before any frame leaves the PC (asked once, like the transcript's).
- ai_local.MODELS gains `qwen3-vl-2b` and `qwen3-vl-4b` (GGUF + its mmproj, sizes and SHA-256 from the published
  files - the implementer looks them up from the model card files list; if a hash cannot be verified, the entry is
  marked "unverified" and the installer refuses it with a sentence); the server is started with `--mmproj`; a
  vision-capable install answers `supports_images`.
- `vision_models.describe_shots(store, provider, path, shots) -> [{"start_ms", "end_ms", "description", "objects",
  "tags"}]` (one frame per shot, a schema-held JSON answer, cached in scenes/<key>.json through the VisionStore),
  `vision_models.search(store, words) -> [(path, start_ms, end_ms, score)]` over the descriptions (word overlap; the
  meaning-based index is step 18), and `vision_models.thumbnail_opinion(provider, frames) -> [score]` that
  thumbnail_scores adds when a vision model is set. (A module of its own beside vision.py, so the two can be built
  at the same time.)
- Graphics are moved by the existing commands: `graphic.update` (a plain text / shape / image graphic's x / y) and
  `clip.transform` (a composition: a motion title, a template instance, a caption template).

## 3. The critic's visual checks and their fixes (rules_engine, agent_runtime)

`ctx["vision"]` is an `Observations` (section 1). New and completed checks, each with a starter rule (rules_engine
STARTER, ids below) and, where Cutroom can fix it alone, an own fix (rules_engine.fixes, run by the runtime like the
fades):

| Check | Finds | Own fix |
| --- | --- | --- |
| `faces` (rule `vision.text_off_faces`, exists) | a caption / title / graphic box intersecting a face box at a time it shows | captions: the caption style's position moves to the top third for that clip (caption.position / the clip's transform y); titles and graphics: moved to the largest face-free area of the same size (a command that moves a graphic) |
| `black_under_title` (rule `vision.title_not_on_black`) | a title shown while the picture under it is black for more than half its time | the title moves to start at the first non-black frame after its start (clip.move), or is flagged when there is none |
| `overlapping_graphics` (rule `vision.graphics_do_not_overlap`) | two text / graphic clips shown at the same time whose boxes intersect by more than 10 % of the smaller | the later one moves below / above the other (the nearest free position on the canvas) |
| `cut_inside_word` (exists) | a cut inside a word | the cut moves to the nearest word gap (an own fix: clip.trim / the extract range adjusted) |
| `safe_zones` (exists) | text in a Short's button area | the text moves up out of the zone |
| `music_over_speech` (rule `audio.music_under_speech`) | music louder than speech (measured: the music's level within 6 dB of the voice's, or louder) where both play | ducking on the music track (the existing duck fix) or its gain down by the difference + 10 dB |
| `protected_cut` (exists) / `quote_cut` (rule `cutting.quotes_whole`) | an Arabic quotation (Arabic script in the transcript of an Urdu / English talk) cut in the middle | the protected range is restored (the cut moved to the quotation's end) |

Every fix is a registered command step marked `own_fix`, so the review shows it with its rule's reason and the
owner can untick it. A check that needs what is not available (no face model, no render) says so once in the trace
and finds nothing - it never blocks.

## 4. Golden tasks with seeded defects and the gate (benchmarks/critic_gate.py)

`benchmarks/critic_gate.py` builds golden tasks from test_media (a talk with a face, a Short, a documentary with
titles and music): **10 tasks, 50 seeded defects** - at least five of each kind of section 3 - each task a project
with its defects recorded (kind, where). It runs the agent runtime's observe -> fix loop on every task with a
scripted planner that proposes nothing (so only the critic acts), counts the defects the critic found and the ones
gone after its fixes (checked again by the same checks AND by an independent check per kind in the gate script
itself), and the time and fix rounds each run used against its Limits. Output: `benchmarks/critic_gate.json` and a
line in the docs. **Gate: found >= 90 % and fixed >= 90 %, no run over its budget.** tests/test_critic_gate.py runs
two tasks (one per family) as the regression test; the full gate runs in Full Self-Test mode.

## 5. Where vision is used

- Auto Edit's pipeline: Analyze -> Plan -> Validate -> Self-check (observe with vision -> fix) -> Review -> Apply;
  the Why tab shows what the critic saw (the frames it looked at as small pictures, the findings, the fixes).
- Template Studio (extension): with a vision model, it looks at its own preview (problems back to the model, one
  round) - the slot of step 11 filled (`api.providers.make("vision")`, the image answer).
- Publish (extension): `pub.suggested_frames()` uses `thumbnail_scores` through a new `api.thumbnail_scores()`
  (read_project) when the core has it.
- The Self-Test: a "vision" part (Quick: the sampler and the face map on the sample talk, the visual checks on two
  seeded tasks; Full: the gate).

## 6. Performance

Measured 2026-11-07 on the development PC (8 threads): a 60 s 1080p30 clip with 16 sample points costs about 3.5 s
(shots 2.7 s, frames 0.8 s, the face pipeline's reading and mapping 33 ms without the model's own time); with a
caption every 3 s (36 points) about 5.5 s a minute; the sample talk (576x432, 5.3 min, 82 points) 1.2 s a minute;
a second fill is all cached (2-4 ms); observe on cached frames 0.04 s. On the owner's 4-core laptop expect about
1.5-2 times that - at or a little over the target below; shot detection is the main cost. The gate: 50 of 50 seeded defects found and fixed with the real YuNet face detector and with the reference one, 58 s in all, no run over its budget.

Sampling uses one FFmpeg call per batch of times per file at 360 px; YuNet runs at about 300 px; caches by content
key; changed ranges only during the loop; the cost per minute of footage on the owner's laptop is measured and
written in the docs (frames, faces, and - with a model - descriptions); defaults keep the background analysis
under a minute per ten minutes of footage without a vision model.

## 7. Questions (QUESTIONS/OPEN.md 32-34, defaults in use)

32. Vision on the owner's laptop (4 cores, 7.8 GB, no graphics card): no vision model by default; the detectors do
    the critic's work. Default: that; a paid model or a GPU PC turns it on.
33. Frames to a paid model: a notice before the first frame leaves the PC, asked once per provider. Default: that.
34. The critic's own fixes are proposed in the review like Vidu's (ticked, with their reasons). Default: that.
