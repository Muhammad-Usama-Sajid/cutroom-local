# The five projects the owner named - what they are and what Cutroom can learn

Research date: 12 November 2026. Pages were read only. Nothing was cloned, installed or run.

Numbers: "stars" and "last push" come from GitHub's public data for each repository on 12 November 2026. "Last push" is the date GitHub records for the newest commit pushed to the repository.

## The key finding

All five names come from **one place**: the winners' page of a contest run by Comfy (the makers of ComfyUI), called **"Open Source Higgsfield"**.

- Page: https://comfy.org/open-source-higgsfield/ ("Updated on November 10, 2026", "Winners are in", "Two weeks of building.")
- "Best Overall", $10,000: **ComfyUI Panorama Stickers**
- "Most Innovative": **Blocksfield**
- "Most Viral": **Imagination Studio**
- "Open Weights Only": **Paint a Plate**

Higgsfield is a paid AI video service. The contest asked people to build open-source tools of the same kind on ComfyUI. So "Open Higgsfield" is most likely the owner's short name for this contest and its entries.

## Summary table

| Name | Repository | Licence file | GPL-compatible? | Stars | Last push | Confidence |
|---|---|---|---|---|---|---|
| Imagination Studio | https://github.com/drowzeys/Imagination-Studio-by-keys-Wasserman | `LICENSE` (Apache-2.0), plus `NOTICE` | Yes, with GPL version 3 | 937 | 10 Nov 2026 | High |
| ComfyUI Panorama Stickers | https://github.com/nomadoor/ComfyUI-Panorama-Stickers | `LICENSE` (MIT) | Yes | 255 | 5 Nov 2026 | High |
| Blocksfield | https://github.com/Hcoder10/blocksfield | `LICENSE` (MIT) | Yes | 38 | 3 Nov 2026 | High |
| Paint a Plate | https://github.com/AInVFX/ainvfx-paintaplate | `LICENSE` (Apache-2.0) | Yes, with GPL version 3 | 105 | 12 Nov 2026 | High |
| "Open Higgsfield" wrappers | The contest family (list below); or https://github.com/Anil-matcha/Open-Generative-AI | Differs by project | Differs | - | - | Medium |

What the Free Software Foundation says about these licences (https://www.gnu.org/licenses/license-list.html):

- MIT (the FSF calls it the Expat License): "This is a lax, permissive non-copyleft free software license, compatible with the GNU GPL."
- Apache 2.0: "This is a free software license, compatible with version 3 of the GNU GPL."

Important: these licences cover the **code**. The AI models each tool downloads have their own licences, and some forbid commercial use. See the notes under each project.

A warning that applies to all four winners: they need very large graphics cards or 48 to 128 GB of memory. None of them can run on an 8 GB PC. For Cutroom they are sources of **ideas**, and in one or two places of small pieces of code.

## 1. Imagination Studio

- **Repository:** https://github.com/drowzeys/Imagination-Studio-by-keys-Wasserman
- **Who publishes it:** GitHub user `drowzeys` ("Keys") with Sam Wasserman of Wasserman Productions. The contest page credits "SamJWasserman & u1tra_instinct" and "@drowzeys".
- **What it does:** In the README's words, "A local film studio: plan a film, generate pictures, video, voices and music, then edit and export it." It runs on Windows, an Apple-silicon Mac or an NVIDIA Linux machine, and is used through a browser page on the same computer.
- **Licence:** "Studio code is **Apache-2.0**: LICENSE, NOTICE". The README adds: "Models and bundled tools retain their own licences. **Qwen-Image-2.1 and MMAudio weights are non-commercial; MiniMax H3 has territory limits; Fish Audio hosted services need separate licensing.**"
- **Stars / last push:** 937 stars, 168 forks; created 4 October 2026; last push 10 November 2026.
- **Hardware:** very large. The README names "128 GB configurations intended for the full feature set" on Windows, and on a Mac "48 GB for pictures only, 96 GB for the standard video install".
- **What a desktop video editor can learn:**
  - **One queue that guards memory.** "Only the Studio's queue checks a job's measured memory peak, unloads its own idle modules ... to make room, waits and then refuses, naming them, when other programs hold the memory". This fits Cutroom's 8 GB limit well: measure what each job needs, free your own idle parts first, and refuse with a clear reason.
  - **Never stop the user's other programs.** Its memory guard "never stops your own programs unless you opt in".
  - **Feature checks on this machine.** "Checks are opt-in renders on this machine ... Each passed recipe enables its tested settings". Offer a feature only after a small test render has passed on the user's PC.
  - **Show the cost before the download.** Its settings page lets the user "see download sizes, measured memory usage and setup commands".
  - **Rules for AI agents.** It gives agents one rule file and one job interface, so an agent cannot start a second heavy job beside a render.
- **What could be reused:** it is Python under Apache-2.0, so small parts could be copied into a GPL-3.0 project with the notice kept. The memory guard script (`scripts/memguard.py`) is the part worth reading. The models cannot be reused on an 8 GB PC.
- **Caution:** its Windows set-up runs a downloaded PowerShell script as administrator. Do not run it on the owner's PC.
- **Confidence: high.** The contest page links this repository under this exact name. A news article describes the same project (https://alphasignal.ai/news/imagination-studio-packs-video-voice-and-image-generation-into-one-local-app ).
- **Rejected:** "ImagineArt" (imagine.art), a commercial website with "Imagine Studios"; `ibimspumo/ImageStudio` and `brycedrennan/imaginAIry`, which have other names and are not in the contest.

## 2. ComfyUI Panorama Stickers

- **Repository:** https://github.com/nomadoor/ComfyUI-Panorama-Stickers
- **Who publishes it:** GitHub user `nomadoor` (shown as "noma_door" on the contest page). Author's notes: https://comfyui.nomadoor.net/en/notes/panorama-stickers/
- **What it does:** In the README's words, "A ComfyUI node set for placing images, videos and 3D in a 360° panorama and shooting it from any viewpoint." You can shoot part of the panorama with a virtual camera, repair that picture with an image model, and put it back exactly where it was.
- **Licence:** `LICENSE`, MIT. GPL-compatible.
- **Stars / last push:** 255 stars, 25 forks; created 1 March 2026; last push 5 November 2026. Written in JavaScript.
- **What a desktop video editor can learn:**
  - **The round trip.** Cut a region out, fix it elsewhere, and paste it back in the same place by carrying a small state record with it ("It goes back to exactly where it was shot"). The same pattern serves Cutroom for any "fix this area of the frame" tool.
  - **A keyframed virtual camera.** "you move stickers and the Camera with Keyframes on the timeline". This is how a 360° or very wide recording is turned into a normal framed shot.
  - **Small timeline details** from its change log: the length field "can show frames or seconds", box selection, a reset button for the zoom, a copy button for easing values.
  - **A plain troubleshooting line** in the README for the most common fault (the browser using software drawing).
- **What could be reused:** little. It is a web editor inside ComfyUI; Cutroom is PySide6. The ideas carry over, the code does not.
- **Confidence: high.** Exact name, linked from the contest page as "Best Overall".
- **Rejected:** `ProGamerGov/ComfyUI_preview360panorama`, a different project that only previews 360° pictures.

## 3. Blocksfield

- **Repository:** https://github.com/Hcoder10/blocksfield
- **Who publishes it:** GitHub user `Hcoder10` (shown as "SquaredCubeRBX" on the contest page).
- **What it does:** It is a game maker, not a video tool: "Type a pitch and get back a playable game: a three.js game that plays in any browser from a link ... or a real Roblox place you open in Studio." Open models plan the game, write it, make its pictures, music and sound in ComfyUI, play it, and repair it, all taking turns on one graphics card.
- **Licence:** `LICENSE`, MIT. GPL-compatible.
- **Stars / last push:** 38 stars, 4 forks; created 30 October 2026; last push 3 November 2026.
- **What a desktop video editor can learn:**
  - **Runs that can resume.** "Each stage's result is kept in `runs/web_<id>/stages/`, so a run resumes after the last finished stage, and `--redo <stage>` reruns a stage and everything after it." A long automatic edit in Cutroom can work the same way.
  - **One model at a time on one card.** "A GPU arbiter time-slices the card." Several AI helpers share a small machine by taking turns, with a display that "shows which model holds the card at each moment".
  - **Look at your own result.** After each step the model plays the game, looks at it, gets the errors and a score, "and keeps fixing until it reads right". For Cutroom: render a preview, check it, then repair.
  - **A "How it was made" page** listing the plan, every generated asset and every change a person made. This is the same idea as Cutroom's record of sources and licences.
- **What could be reused:** nothing directly. It builds games.
- **Confidence: high.** Exact name, linked from the contest page as "Most Innovative". No other project with this name was found.

## 4. Paint a Plate

- **Repository:** https://github.com/AInVFX/ainvfx-paintaplate
- **Who publishes it:** the GitHub organisation `AInVFX` (https://www.ainvfx.com/open-source/ ).
- **What it does:** "A ComfyUI node pack with its frontend for VFX plates. Paint on the first frame to erase, add or relight, and the edit carries through the shot." It can also turn painted shapes into smoke or fire, and it exports in the same format as the source.
- **Licence:** `LICENSE`, Apache-2.0, for the code. Its test clips are "synthetic, CC BY 4.0". The models it needs have their own licences; the README tells the user to "Accept the licences of the gated models".
- **Stars / last push:** 105 stars, 17 forks; created 25 October 2026; last push 12 November 2026.
- **Hardware:** "Recommended and tested with 32 GB of VRAM or more." The models are "about 60 GB".
- **What a desktop video editor can learn:**
  - **Edit one frame, apply to the whole shot.** The user paints once on the first frame and sees the result "on that frame in seconds", before the long job starts.
  - **Export that changes nothing else.** Export writes "same file type, bit depth, frame numbers, colour tags, timecode, audio and EXR layers, with every untouched pixel identical to the plate." For Cutroom this is a clear rule to test: after an edit, frames and streams that were not touched must be identical to the source.
  - **Warn before the job, not after.** "The page warns when a plate above 2K opens on a card under 48 GB."
  - **A rented-computer path for small PCs.** "On a smaller card or a Mac, run it on Runpod". This is the same idea as Cutroom's Local / Paid / Mixed choice.
  - **Honest timing numbers** in the README, with the date and the card used.
- **What could be reused:** the code licence allows it, but the tool needs ComfyUI and a 32 GB card. Object removal of this kind is only possible for Cutroom as a paid or remote job.
- **Confidence: high.** Exact name; the README says it is the "Winner of the Open Weights Only category".
- **Rejected:** Lightricks' "Clean Plate" add-on model for LTX (a model, not this tool) and `lukas-blecher/cleanplateblender` (a Blender add-on).

## 5. "Open Higgsfield" wrappers

The owner gave only the words "Open Higgsfield". There are two readings. I give both.

### Reading A (most likely): the contest family, "Open Source Higgsfield"

The four names above are its winners, so the fifth name is most likely the contest itself: open-source tools that do what Higgsfield does, built around ComfyUI.

- Winners' page: https://comfy.org/open-source-higgsfield/
- A community list of the entries: https://github.com/jutsuhq/open-source-higgsfield - "every #OpenSourceHiggsfield project from ComfyUI's challenge". Licence file `LICENSE` (CC0 1.0). 105 stars, last push 11 November 2026.

Entries on the winners' page that are closest to a video editor:

| Entry | Repository | Licence file | Stars | Last push | Why it matters to Cutroom |
|---|---|---|---|---|---|
| Sonder App | https://github.com/SonderSaid/ComfyUI-Sonder-Editor | `LICENSE` (GNU GPL version 3) | 42 | 10 Nov 2026 | "a timeline-based video editing studio for ComfyUI". "Each result comes back onto the timeline as a take you can compare with earlier ones, keep or redo." Same licence family as Cutroom. |
| Max Editor | https://github.com/xentome/EDITS-WITH-AI | `LICENSE` (Apache-2.0) | 11 | 6 Nov 2026 | Works on "a 12 GB RTX 3060". An AI agent works inside the app and "every change they make is marked «✎ agent» in the page, and you keep or change it." |
| Freefield | https://github.com/neuregex/freefield | `LICENSE` (MIT) | 1,125 | 6 Nov 2026 | "Open-source Higgsfield on ComfyUI: 120 image, video, VFX and audio apps" |

Also found by searching GitHub, not on the winners' page: https://github.com/BeatAPI/BeatDesign (`LICENSE` Apache-2.0, 348 stars, last push 4 November 2026): "Local-first AI canvas and timeline. Any MCP agent. Open-source alternative to Higgsfield."

### Reading B: projects literally named "Open Higgsfield", and real clients of Higgsfield's paid service

| Project | Repository | What it is | Licence file | Stars | Last push |
|---|---|---|---|---|---|
| Open-Higgsfield-AI (now renamed) | https://github.com/Anil-matcha/Open-Higgsfield-AI now leads to https://github.com/Anil-matcha/Open-Generative-AI | A web studio that sends requests to a paid cloud service (MuAPI). It advertises "600+ models" and "No content filters". | `LICENSE` (MIT) | 34,152 | 11 Nov 2026 |
| open-higgsfield | https://github.com/wide-trace/open-higgsfield | A web studio: "38 models from one prompt bar". The user must add his own "platform key". | **No licence file** | 5,716 | 17 Sep 2026 |
| Higgsfield Python client | https://github.com/higgsfield-ai/higgsfield-client | "The official Python SDK for Higgsfield AI" | `LICENSE` (Apache-2.0) | 141 | 17 Sep 2026 |
| Higgsfield CLI | https://github.com/higgsfield-ai/cli | The company's own command-line tool | `LICENSE` (MIT) | 708 | 22 Oct 2026 |
| higgsfield-mcp-unified | https://github.com/Hikhakk/higgsfield-mcp-unified | "Local-first MCP server for the Higgsfield AI API" | `LICENSE` (MIT) | 105 | 17 Oct 2026 |

Notes on Reading B:

- A repository with no licence file gives no right to reuse its code. That rules out `wide-trace/open-higgsfield` for reuse, however many stars it has.
- `Anil-matcha/Open-Generative-AI` is a front end for a paid cloud service, with a great deal of advertising in its README and a "no content filters" selling point. It is neither offline nor a good fit for this project.
- Every real Higgsfield client needs a paid Higgsfield account and sends the user's material to Higgsfield's servers. That can only ever be an optional "Paid" path in Cutroom.

### What a desktop video editor can learn from this family

- **Takes on the timeline** (Sonder): every AI result is kept as a take beside the earlier ones, so the user compares and chooses. This fits "AI edits apply directly, with undo".
- **Mark what the AI changed** (Max Editor): a visible mark on each change made by an agent.
- **A small, plain interface for a paid service** (the official Python client): send a job, wait for the result, read the keys from the environment and never from a file in the project. The README's example is `higgsfield_client.subscribe('bytedance/seedream/v4/text-to-image', arguments={...})`.
- **What could be reused:** Sonder Editor is GNU GPL version 3, so its code can be combined with Cutroom's; it is built for ComfyUI, so in practice it is a design to study. The official Python client (Apache-2.0) could be an optional dependency if the owner ever wants Higgsfield as a paid provider.

### Confidence and what the owner should send

- **Confidence: medium.** That the owner's list comes from the Comfy contest is near certain (four exact names). Which "Open Higgsfield" item he had in mind is not certain.
- **Rejected:** https://github.com/higgsfield-ai/higgsfield (6,326 stars, Apache-2.0) is the company's tool for training models on many graphics cards. It has nothing to do with making videos. `ClabstreamTeam/Open-Higgsfield-AI` (383 stars, no licence file) carries the same description as an earlier version of the Anil-matcha project and looks like a copy of it.
- **If the owner meant one particular wrapper, he should send its link.** If he meant the contest, Reading A answers it.

## What I could not verify

- I did not run or install anything, so every statement about what a tool does comes from its own README or from the contest page.
- Hardware needs and timings are the authors' own figures.
- Model licences were not read one by one. Each project's README says the models keep their own licences.
- No site in this part refused automated reading.

## Recommendation

1. All five names are identified; four with high confidence, "Open Higgsfield" with medium confidence (most likely the Comfy contest family).
2. None can run on an 8 GB PC; take the ideas: a memory-guarding job queue and per-machine feature checks (Imagination Studio), export that leaves untouched frames identical (Paint a Plate), resumable stages (Blocksfield), takes and visible AI marks on the timeline (Sonder Editor, Max Editor).
3. Read first: Sonder Editor (GNU GPL version 3, a timeline editor) and Imagination Studio's memory guard; the owner should send a link only if he meant a specific "Open Higgsfield" wrapper.
