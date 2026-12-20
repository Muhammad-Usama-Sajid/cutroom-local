# Cutroom Local

**An offline desktop video editor for Windows with Premiere Pro–style editing, After Effects–style motion graphics, and an AI auto-edit agent. The AI only makes decisions; the editor's own code does every edit and every render.**

> 🚧 **Status: about 80% complete, under active development.** The editing and motion-graphics engine is largely done and tested. The fully automatic "drop a video in, get a finished edit out" product is still being tuned.

![Python](https://img.shields.io/badge/Python-3.13-3776AB) ![Qt](https://img.shields.io/badge/PySide6-Qt_6-41CD52) ![FFmpeg](https://img.shields.io/badge/FFmpeg-GPL_build-007808) ![ONNX](https://img.shields.io/badge/ONNX_Runtime-DirectML-blue) ![Tests](https://img.shields.io/badge/tests-~4,600-brightgreen) ![License](https://img.shields.io/badge/license-GPL--3.0--or--later-blue)

---

## The goal

> *You drop a video in. A finished, fully edited video comes out.*

It is built first for Urdu / English talks and short-form video (Shorts, Reels). Quran text comes only from verified sources, and recitation is never cut.

## Design principle: AI decides, code executes

I didn't want the AI to "draw" or "render" anything. It works like a director giving instructions to a precise machine:

```
 video ──► transcription, silence, loudness ──► brief (facts + allowed choices)
              (no language model)                    │
                                                     ▼
                                     AI answers closed questions using only
                                     the IDs the brief offers  (edit_compile.py)
                                                     │
                                                     ▼
                     deterministic compiler ──► list of registered editor commands
                                                     │
                     each step validated, dry-run on a copy, cut edges snapped
                     to the measured sound (cut_edges.py), applied as ONE undo step
                                                     │
                                                     ▼
                           FFmpeg / PyAV / ThorVG render the result
```

- **With no AI at all, it still produces an edit.** `default_choices()` answers every question by rules.
- **Motion graphics:** the AI *names* a preset from the library and fills in its words. It never designs the animation itself (`anim_library.py`).
- **Never AI:** transcription, pause detection and loudness are signal processing only.
- **Separate, optional extras** (off by default): AI-written animation code for Remotion / HyperFrames, which the editor checks and renders; AI review of contact sheets of the finished edit; and image, video and voice generation in paid mode within a budget.

## Features

The project tracks every feature in a capability register (`CAPABILITY_REGISTER.csv`): **484 features, 415 with automated tests, 13 reviewed by hand on Windows, 48 still pending.**

### Premiere Pro–style editing ✅ done and tested
| Area | Features |
|---|---|
| Timeline | Multitrack timeline; razor, slip, slide, roll and ripple edits; insert / overwrite; J/K/L playback; markers; nested and multiple sequences |
| Multicam | Multicam editing with sync by sound (FFT with drift correction) or by timecode |
| Speed | Speed ramps, time remapping, optical flow, reverse, freeze frame |
| Transitions | Dissolve, wipe, slide, push |
| Colour | Colour wheels, curves, HSL, LUTs, shot matching, scopes, OpenColorIO |
| Audio | Mixer, EQ, compressor, ducking, EBU R128 loudness, noise reduction, stem separation |
| Captions | Offline transcription (whisper.cpp), cutting by editing the transcript, SRT / ASS import and export, burn-in, Urdu Nastaliq right-to-left shaping |
| Export | H.264 / H.265 / ProRes 4444 with NVENC hardware encoding, an export queue, OTIO / FCP XML / EDL interchange |

### After Effects–style motion graphics
| Status | Features |
|---|---|
| ✅ Done and tested | Keyframes (hold / linear / ease / Bézier), value and speed graphs, motion paths, parenting, motion blur, expressions (wiggle / bounce / repeat), pen masks, track mattes, blend modes, chroma and luma key, point and planar tracking, tracked masks, 2.5D "3D layers", kinetic typography, Lottie import, motion templates, 21 ready animation presets |
| 🚧 Pending | 3D cameras and lights, extrusion, rotoscoping, object removal, paint / clone, puppet tool, parameter linking, scripting |

### AI auto-edit (in progress)
- Auto-edit plans for Shorts, long talks and documentaries.
- AI-chosen motion graphics from the preset library.
- Self-review rounds on contact sheets of the finished edit.
- Local models by default (Qwen3 1.7B / 4B / 8B and Qwen3-VL through llama.cpp, Ollama or LM Studio).
- About 208 editor commands are registered, so the AI, an MCP server, and a CLI can all drive the editor.

## 💰 AI cost

**The default costs $0.** A local Qwen model runs on the PC. Claude through the Claude Code CLI uses an existing subscription, so the code counts it as $0 and removes any API key from that process.

**Budget control (`ai_budget.py`):**
- Default budget: **$1.00 per video**. The hard maximum is $1,000.
- `Guard.before()` stops a request **before** it is sent if the money spent so far plus the most it could cost would go over the budget.
- It never silently falls back to a different model.
- Three modes:
  - **local:** everything on the PC.
  - **paid:** a cloud model.
  - **mixed:** only planning, vision, ranking, director, editor and graphics decisions go to a paid model.
- Token estimates: about 3 English characters per token, with each Urdu / Arabic character counted as one token. Each image counts as 1,800 tokens, and output is capped at 16,000 tokens.

**Prices in the model catalogue** (checked Nov 2026; per million tokens, input / output):

| Model | Price |
|---|---|
| Claude Opus 5.5 | $4 / $20 |
| Claude Sonnet 5.5 | $2 / $10 |
| Claude Haiku 5.5 | $0.10 / $0.50 |
| GPT-5 mini | $0.25 / $2 |
| Gemini 3.8 Flash | $0.75 / $3.75 |
| Image generation | ~$0.034 per picture |
| Video generation | ~$0.07 per second |
| Cloud Whisper transcription | $0.04 per audio hour |
| Voice generation | $0.08 per 1,000 characters |

**Measured:**
- Local model on a laptop CPU (i7-8665U): 9–13 tokens/s. On an RTX GPU (Vulkan): 8,420 tokens in 6.7 s.
- One video uses about 9 AI requests plus 3 review rounds. The editor's tool manual is about 35,000 tokens and is cached.
- $1 buys about 14 s of generated 720p video, or about 30 generated pictures.
- *Estimate:* one paid planning request (~35k tokens in, ~4k out) on Opus costs about $0.22, so a typical paid auto-edit stays within the $1 default budget.

## Hard engineering problems I solved

| Problem | Result |
|---|---|
| Slow export | **10.5× faster**: 501 s down to 47.6 s for 20 s of footage |
| Slow transcription | **90–140× faster**: a 30-minute Urdu talk in 192 s |
| Motion-title export | **~90× faster** |
| Cold "complete edit" | 378 s down to 48 s |
| Frame-rate drift | Exact rational frame rates (29.97 / 59.94) and a millisecond timing contract (`TIMING_CONTRACT.md`); fixed an iPhone 59.94 fps crash |
| FFmpeg audio bug | The sidechain compressor dropped its last ~37 ms; found and fixed |
| Preview speed | Paused-preview frames are computed inside the app, with no FFmpeg process per frame (`frame_graph.py`) |
| Overlay pipeline | Overlays are streamed into the export through named pipes |
| Low-end hardware | Runs on an 8 GB laptop, with a memory-leak guard in the tests |

## Development timeline

The dates come from the project's private Git history (623 commits, 4 Nov – 4 Dec 2026). That history is not published, because it contains my personal working notes. From now on, new work is committed here.

**How it was built:** by me with AI coding assistants (Claude Code). I designed, directed, tested and reviewed every part.

| Date (2026) | Milestone |
|---|---|
| Before 4 Nov | Module 1: the core editor (import, timeline, preview, export) |
| 4–7 Nov | First commit; caption import and export (SRT / ASS), audio tools, keyframed effects and compositions (337 commits in 4 days) |
| 12–14 Nov | Remotion / HyperFrames animation engines; publishing to four platforms; a test safety net with per-test timeouts and a leak guard |
| 15 Nov | Timeline repaint on a playhead move: 260–380 ms down to under 1 ms |
| 16–21 Nov | 55 professionally edited Shorts broken down into 58 techniques; the auto-edit agent edits by that rule book |
| 28 Nov – 4 Dec | Protection for verse captions and recitation; proof runs of the auto-edit |
| Now | About 80% complete; the auto-edit is being tuned |

## Size

| | Files | Lines |
|---|---|---|
| Python source | 365 | ~232,000 |
| Tests | 463 files, ~4,600 test methods | ~118,000 |

## Tech stack

- **App:** Python 3.13, PySide6 / Qt 6
- **Media:** FFmpeg (GPL build), PyAV, numpy, OpenCV, NVENC / NVDEC
- **Motion graphics:** ThorVG; optional Remotion and HyperFrames (Node)
- **On-device ML:** ONNX Runtime (CPU / DirectML) for faces, vocal separation, speech enhancement, inpainting (MI-GAN) and SigLIP2; Silero VAD; whisper.cpp
- **Local LLMs:** llama.cpp, Ollama or LM Studio (Qwen3 family)
- **Integration:** MCP server, CLI, extension API

## What is not in this repository

- **Models and test media:** about 3.5 GB, downloaded separately.
- **Personal notes and screenshots:** my own working notes, and screenshots that used third-party footage.
- **Keys:** API keys are never stored in files. They live in Windows Credential Manager or are encrypted with DPAPI.

## Run

```powershell
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt
.\.venv\Scripts\python main.py
```

## Author

**Muhammad Usama Sajid** · BS Computer Science, University of Gujrat (2022)

## License

GPL-3.0-or-later (it links a GPL build of FFmpeg). Third-party licences are listed in [DEPENDENCIES.md](DEPENDENCIES.md).
