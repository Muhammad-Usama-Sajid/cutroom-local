# Render engines: Remotion and HyperFrames

Status: installed and smoke-tested in the development environment on 12 November 2026. Nothing here is wired
into Cutroom yet. This file records what is installed, what the tests measured, what the licences allow, and a
design for driving the engines from Cutroom later.

**Research only, not legal advice.** Every licence statement below is quoted or paraphrased from the source named
next to it, as read on 12 November 2026. Before any release that touches these engines, re-read the sources, and
ask the rights holder in writing where this file says so.

---

## 1. What is installed

Both engines live outside the app repository in `C:\Users\User\CutroomEngines`, one folder per engine. Nothing
was installed into `C:\Users\User\VideoEditor` or its `.venv`. Node v26.13.0 and npm 11.20.0 come from
`C:\Program Files\nodejs`.

| | HyperFrames | Remotion |
|---|---|---|
| Folder | `C:\Users\User\CutroomEngines\hyperframes` (project: `lower-third\`, test: `frametest\`) | `C:\Users\User\CutroomEngines\remotion\lower-third` |
| How it was installed | `npm install --save-exact --ignore-scripts hyperframes@0.9.35`, then the official `npx hyperframes init lower-third --example blank --non-interactive --skip-skills` | The official `npx create-video@4.0.543 --yes --blank --no-tailwind lower-third`, run with `npm_config_ignore_scripts=true` |
| Pinned versions | `hyperframes` 0.9.35 (published 2026-11-11 22:53 UTC; integrity `sha512-QwG6OpS7…XrMQ==`) | `remotion`, `@remotion/cli` 4.0.543 (published 2026-11-11 16:43 UTC; integrity `sha512-p3PS2+Zs…XbqIA==`); `create-video` 4.0.543; react / react-dom 19.3.1. All exact versions in `package.json`, lockfile kept. |
| npm packages | 127 entries in the lockfile | 386 entries in the lockfile |
| Browser | chrome-headless-shell **152.0.7977.30** (Chrome for Testing, from `storage.googleapis.com/chrome-for-testing-public`), via `hyperframes browser ensure`, placed in `hyperframes\cache\chrome` by `HYPERFRAMES_CACHE_DIR` | chromium-headless-shell **158.0.8127.2** (Remotion's own build, from `remotion.media`), via `remotion browser ensure`, placed in `node_modules\.remotion` |
| Browser download | 119.5 MB zip (HTTP Content-Length 119 527 247) | 131.1 MB (the CLI's progress figure) |
| FFmpeg | None of its own. It used ffmpeg 9.0.2 from PATH (winget Gyan build). `HYPERFRAMES_FFMPEG_PATH` / `HYPERFRAMES_FFPROBE_PATH` can point it at Cutroom's bundled ffmpeg. | Bundled ffmpeg 7.1 in `@remotion/compositor-win32-x64-msvc` (29 MB) |
| Disk, packages | 108 MB `node_modules` | 386 MB `node_modules` without the browser (this includes the bundler cache) |
| Disk, browser | 270 MB unpacked | 303 MB unpacked |
| Disk, total folder | **389 MB** (packages, browser, 1.3 MB of font cache, test outputs) | **698 MB** |
| Also outside the folder | `%USERPROFILE%\.hyperframes\` (9 KB: `config.json` with `telemetryEnabled: false` and an anonymous id; `install-state.json`) | none found |
| Shared npm cache | `%LOCALAPPDATA%\npm-cache` is 1.1 GB in total. It is shared with other projects, so the growth from these installs was not separated. | (same) |

**Install scripts.** Before installing, the `scripts` of `hyperframes`, `remotion`, `@remotion/cli` and
`create-video` were read on npm; none of them has an install-time script. Both installs ran with scripts
disabled. In each lockfile, the only package that has an install script is `esbuild`, whose `postinstall` is
`node install.js`, an optional binary check. It never ran: `esbuild --version` works without it (0.28.2), and
Remotion's template itself sets `"allowScripts": {"esbuild": false}`.

**Side effects.** `create-video` ran `git init` and `git add` in `remotion\lower-third`. Its `git commit` then
failed with exit code 128, so an empty repository with staged files remains there. No commit exists. It is
harmless, and that `.git` folder can be deleted.

**Environment.** Source `C:\Users\User\CutroomEngines\hyperframes\env.sh` before running HyperFrames. It sets
`HYPERFRAMES_CACHE_DIR`, `HYPERFRAMES_NO_TELEMETRY=1`, `DO_NOT_TRACK=1`, `HYPERFRAMES_SKIP_SKILLS=1`,
`HYPERFRAMES_NO_UPDATE_CHECK=1` and `npm_config_ignore_scripts=true`.

**Dependency licences** (read from each package's `package.json`):
- HyperFrames: 56 MIT, 8 Apache-2.0, 6 ISC, 2 BSD-3-Clause, 1 CC0. One package, `@img/sharp-win32-x64`, is
  "Apache-2.0 AND LGPL-3.0-or-later" because it contains libvips.
- Remotion: 255 MIT, 22 ISC, 18 Apache-2.0, 20 BSD.
  - Remotion's own packages say "SEE LICENSE IN LICENSE.md" or "Remotion License".
  - mediabunny and three of its encoders are MPL-2.0.
  - caniuse-lite is CC-BY-4.0.
  - `@remotion/compositor-win32-x64-msvc` and `@remotion/media` declare no licence.
  - Remotion's bundled ffmpeg was configured with both `--enable-gpl` and `--enable-libfdk-aac`. Normally that
    combination also needs `--enable-nonfree`. One more reason never to redistribute it (noted, not analysed).

### Telemetry

| Engine | What it does | What we did | What stays |
|---|---|---|---|
| HyperFrames CLI | Usage telemetry is on by default. It sends command names, render performance, system info and an environment fingerprint (`docs/packages/cli.mdx`, "telemetry"). | `HYPERFRAMES_NO_TELEMETRY=1` and `DO_NOT_TRACK=1` for every run, and `hyperframes telemetry disable`. After all the renders, `telemetry status --json` reports `enabled: false` and `commandCount: 0`. | An anonymous id is still written to `~/.hyperframes/config.json`. Turning telemetry off also leaves HyperFrames' canary roll-outs; their docs say so. |
| HyperFrames update and skills checks | It checks for updates and skills | `HYPERFRAMES_NO_UPDATE_CHECK=1`, `HYPERFRAMES_SKIP_SKILLS=1`, `--skip-skills` | — |
| HyperFrames compiler fonts | When a CSS font family (here "Segoe UI" and Arial) is not resolvable as a deterministic font, it **fetches Inter and Roboto from Google Fonts** and caches them in `cache\fonts`. | Not turned off; no switch was found. | **A network fetch on the first render.** Cutroom must supply its own font files with `@font-face` (section 5). |
| Remotion 4.0.543 server-side render | Its docs (`/docs/telemetry`) say server-side rendering "only sends telemetry when a license key is set". The code (`@remotion/renderer/dist/render-media.js`, `sendTelemetryAndResolve`) skips the usage event only when `licenseKey === null`. | `--license-key` was never passed, so no usage event was sent. | **Do not pass `--license-key=free-license`.** The code then still sends a usage event, with a null key. The docs say such an event carries the IP address and whether the render was a video or a still. In Remotion 5.0, telemetry becomes mandatory, but only for Company-License "Automators" customers. It stays voluntary for Free-License users (`/docs/license/faq`, "Does Remotion have telemetry?"). |

---

## 2. Smoke-test results

The job, for both engines: a 3 s, 1920x1080, 30 fps lower third. A title and a subtitle slide in with easing:
- a bar slides in over 0-0.6 s;
- the title slides and fades in from 0.15 s;
- the subtitle slides and fades in from 0.35 s;
- the easing is Cutroom's "Enter" curve, cubic-bezier(0.16, 1, 0.3, 1).

Each engine rendered:
- an opaque MP4 on a dark background;
- a ProRes 4444 `.mov` with alpha;
- a VP9 `.webm` with alpha.

**How the outputs were checked:**
- Cutroom's bundled `dist\Cutroom Local\ffmpeg\ffprobe.EXE` 9.0.2, with `-count_frames`.
- Alpha: the mean of the alpha plane on frames 0, 15, 45 and 89, read with ffmpeg `alphaextract` + `signalstats`.
  VP9 alpha is read through the `libvpx-vp9` decoder, because the native vp9 decoder drops the alpha side data.
- A contact sheet of frames 6, 15 and 60 from both engines, looked at by eye. Both show the same animation.
  HyperFrames drew it in Inter/Roboto, Remotion in the system font, Segoe UI.

**Test conditions.** Times are wall-clock and include engine start-up and bundling. Renders ran one at a time, with
one browser worker (`--concurrency=1` / `--workers 1`), while Cutroom's test suite and other programs were using
the 8 GB laptop. Free commit memory was about 0.9-1.6 GB throughout, so these times are pessimistic.

| Engine | Output | Wall time | Codec / profile | pix_fmt | Frames | Duration | Size | Alpha mean f0 / f15 / f45 / f89 |
|---|---|---|---|---|---|---|---|---|
| Remotion | `remotion-lt.mp4` | **18.8 s** | h264 High | yuvj420p (full range) | 90 | 3.000 s | 88 KB | (opaque) |
| Remotion | `remotion-lt-alpha.mov` | **27.4 s** | prores 4444 | yuva444p12le | 90 | 3.000 s | 8.8 MB | 0.0 / 1.76 / 2.08 / 2.08 |
| Remotion | `remotion-lt-alpha.webm` | **27.4 s** (third attempt) | vp9 Profile 0, tag `ALPHA_MODE=1` | yuv420p + alpha side data | 90 | 3.000 s | 89 KB | 0.0 / 1.76 / 2.09 / 2.09 |
| HyperFrames | `hf-lt.mp4` | **43.9 s** (first render, which included fetching the fonts) | h264 High | yuv420p | 90 | 3.000 s | 85 KB | (opaque) |
| HyperFrames | `hf-lt-alpha.mov` | **46.7 s** | prores 4444 | yuva444p12le | 90 | 3.000 s | 8.5 MB | 0.0 / 1.71 / 2.07 / 2.07 |
| HyperFrames | `hf-lt-alpha.webm` | **33.6 s** (`--no-browser-gpu`) | vp9 Profile 0, tag `ALPHA_MODE=1` | yuv420p + alpha side data | 90 | 3.000 s | 172 KB | 0.0 / 1.71 / 2.07 / 2.07 |
| HyperFrames | frame test, 90 RGBA PNGs | **28.4 s** | png | rgba | 90 | — | — | see section 3 |

The alpha means are what they should be. Frame 0 is fully transparent. Later frames are mostly transparent: about
2/255 on average, because only the lower third is opaque.

The outputs are in `C:\Users\User\CutroomEngines\remotion\lower-third\out\` and
`C:\Users\User\CutroomEngines\hyperframes\lower-third\out\`. The files named `diag-*.webm` in Remotion's `out\`
folder are leftovers from diagnosing the VP9 failures below.

**Failures seen, with the exact errors.** Every one of them happened while free commit memory was about 1 GB.
- **Remotion MP4, first attempt, `--concurrency=2`.** The error was `x264 [error]: malloc of size 7088704 failed`,
  then `Conversion failed!`, at `waitForPrestitcherIfNecessary (…render-media.js:306:23)`. With `--concurrency=1`
  the render succeeded.
- **Remotion VP9 alpha, at full size, failed twice.**
  - The errors were `[libvpx-vp9] Error encoding alpha frame: Success`, then
    `Error encoding a frame: Invalid data found when processing input`, then `Conversion failed!`.
  - These all worked at the time:
    - the same render at half size;
    - VP9 at 1080p without alpha;
    - a 10-frame run with alpha;
    - transcoding the ProRes file to VP9 alpha with Remotion's own ffmpeg.
  - The third full attempt succeeded. The likely cause is memory pressure; that is unconfirmed.
- **HyperFrames MP4.** It logged
  `[WARN] [Render] Streaming encoder spawn failed; falling back to disk-frame encode … "error":"spawn UNKNOWN"`. It
  then fell back on its own, and the output was correct. Separately, one `hyperframes lint` call failed with
  "The system cannot execute the specified program." and succeeded on retry.
- **HyperFrames GPU probe.** It reported `software (puppeteer unavailable)` on one run and
  `hardware (… Intel UHD Graphics 620 … D3D11)` on the next. To keep the output deterministic, Cutroom must pass
  `--no-browser-gpu`.

**What this means for Cutroom.** On this laptop, both engines render at roughly 6-16 s per second of 1080p
output. Renders fail intermittently when memory is short. The bridge must therefore:
- run one render at a time;
- retry once on the known transient errors;
- check every output, never trusting the exit code alone.

---

## 3. HyperFrames without GSAP

**Result: it works, and it is frame-accurate.**

**The lower third** (`hyperframes\lower-third\index.html`) contains **no script at all**.
- Its motion is plain CSS `@keyframes` with `cubic-bezier` easing.
- Text and colours come from HyperFrames variables:
  - `data-composition-variables` declares the variables;
  - `data-var-text` binds the text;
  - `var(--accent)` and `var(--bg)` read the colours;
  - `--variables-file props\alpha.json` supplies the values.
- The template is data, which fits Cutroom's "templates contain no code" rule.
- `hyperframes lint` reported 0 errors once `data-no-timeline` was set on the root. Without it, the producer
  waits 45 s for a GSAP timeline that never comes.
- It rendered correctly in all three formats (section 2).

**The frame-accuracy test** (`hyperframes\frametest\index.html`) has three markers, each moving linearly by
900 px:
- A: a CSS animation over 0-3 s;
- B: a Web Animations API `element.animate()` with the same timing;
- C: a CSS animation inside a clip that starts at 1 s (`data-start="1"`) and moves over 2 s.

It was rendered as an RGBA PNG sequence. The marker's left edge was measured on every frame (with
`frametest.py` in the scratchpad). Expected positions were x = 10n for A and B, and x = 15(n-30) for C, hidden
before frame 30. **All 270 checks matched exactly (0 mismatches)**. For example, frame 31 gave A = 310, B = 310,
C = 15, and frame 89 gave 890 / 890 / 885. Both seek paths are exact, including clip-relative time:
- HyperFrames' CSS adapter (`packages/core/src/runtime/adapters/css.ts`);
- its WAAPI adapter (`waapi.ts`).

**Is GSAP loaded during a render?** A diagnostic line drawn into the frame showed `gsap=null | srcs=` (empty):
- no external script was loaded;
- no GSAP object exists;
- `window.gsap` is a property that HyperFrames' own early stub defines, set to `null` until a page loads GSAP.

So the render runs no GSAP code. The pluggable layer is documented in `docs/concepts/frame-adapters.mdx`
(`FrameAdapter`, "experimental v0 API"). It ships adapters for:
- GSAP;
- CSS;
- the Web Animations API;
- Anime.js;
- Lottie;
- Three.js;
- TypeGPU;
- maps libraries.

**Caveats** for a GSAP-free pipeline:
- The npm package **contains GSAP 3.15.0** in `node_modules\hyperframes\dist\vendor\npm\gsap@3.15.0\`
  (`gsap.min.js`, `CustomEase.min.js`, `MotionPathPlugin.min.js`). The Studio preview serves it.
- The `init` scaffold, even `--example blank`, adds `<script src="https://cdn.jsdelivr.net/npm/gsap@3.15.0/…">`.
- Many registry blocks load or vendor GSAP. Its `CREDITS.md` names them, for example `code-slice-hero` and
  `glass-shard-title`.
- The compiler can rewrite a missing local GSAP script to the CDN (`rewriteUnresolvableGsapToCdn`).

Cutroom must therefore write its own HTML and never call `init` or `add` in its pipeline. Section 5 adds a check
that refuses any job page that mentions GSAP.

---

## 4. What is allowed and what is restricted

Research only, not legal advice. Sources were checked on 12 November 2026.

### Sources

| Item | Source URL(s) | Checked |
|---|---|---|
| Remotion licence | https://github.com/remotion-dev/remotion/blob/main/LICENSE.md (raw copy fetched; identical to the research clone at 0501ac3, 11 Nov 2026) | 2026-11-12 |
| Remotion FAQ, terms, telemetry | https://www.remotion.dev/docs/license/faq · https://www.remotion.dev/docs/terms (the "v5.0" terms, "will take effect upon the release of Remotion 5.0") · https://www.remotion.dev/docs/terms-4-0 · https://www.remotion.dev/docs/telemetry · https://www.remotion.dev/docs/license/pricing · the 5.0 licence change: https://github.com/remotion-dev/remotion/pull/3750 | 2026-11-12 (FAQ and telemetry fetched live; the terms read from the docs source at 0501ac3) |
| Remotion npm | https://www.npmjs.com/package/remotion (license field "SEE LICENSE IN LICENSE.md") | 2026-11-12 |
| HyperFrames licence | https://github.com/heygen-com/hyperframes/blob/main/LICENSE (Apache-2.0, fetched live) · https://www.npmjs.com/package/hyperframes (license "Apache-2.0") · https://github.com/heygen-com/hyperframes/blob/main/CREDITS.md | 2026-11-12 |
| HyperFrames telemetry, render, adapters | https://hyperframes.heygen.com/packages/cli (`docs/packages/cli.mdx`) · `docs/concepts/frame-adapters.mdx` · `docs/concepts/variables.mdx` (the clone at ef5cdeb, 11 Nov 2026) | 2026-11-12 |
| GSAP licence | https://gsap.com/standard-license/ (effective 30 April 2025, last modified 30 May 2025) · npm `gsap` 3.15.1, license "Standard 'no charge' license: https://gsap.com/standard-license." | 2026-11-12 |
| Chrome for Testing / headless shell | https://storage.googleapis.com/chrome-for-testing-public/152.0.7977.30/win64/chrome-headless-shell-win64.zip (119 527 247 bytes) · https://developer.chrome.com/blog/chrome-for-testing · the files `ABOUT` and `LICENSE.headless_shell` inside the download | 2026-11-12 |

### Remotion (source-available, not open source)

The current licence is `LICENSE.md` for 4.x.
- **Free Licence** for "an individual", "a for-profit organization with up to 3 employees", non-profits, and
  anyone evaluating it.
- **Allowed:** using it "non-commercially or commercially for the purpose of creating videos and images and to
  modify the software to their own liking".
- **Disallowed:** "to copy or modify Remotion code for the purpose of selling, renting, licensing, relicensing,
  or sublicensing your own derivate of Remotion."
- **Larger organisations** need a Company Licence. The terms place "video editors, prompt-to-video tools,
  automated video pipelines" under "Remotion for Automators": $0.01 per render, $100 per month minimum.
- **"Automation"** means "owning code that calls … `npx remotion render`" programmatically. "Free License Users
  may build automations without purchasing Renders."
- **Rendering services:** it is not allowed to "allow end-users to bring/upload their own Remotion code". It *is*
  allowed to "build a video editor that enables end-users to edit their video through a drag-and-drop user
  interface". The v5 terms add **Native application distribution**:
  - a desktop app may use Remotion "provided the User introduces an abstraction layer";
  - when Remotion is bundled in a distributed app, "the regular licensing requirements still apply";
  - a Company Licence must be held for a year after the last release.

**The questions:**
- **May Cutroom download Remotion when the user asks?** Probably yes, with conditions.
  - The user's own npm fetches it from the official registry into the user's own folder; Cutroom does not
    redistribute it.
  - **The user becomes a Remotion user and must qualify.** An individual or a team of 3 or fewer is free. A
    company of 4 or more needs a Company Licence, probably "Automators" ($100 per month minimum), because
    Cutroom's code calls `remotion render` programmatically on their machine.
  - Cutroom must show this before the download, with the link to https://www.remotion.dev/docs/license.
- **May Cutroom drive Remotion as a separate process?**
  - **On the licence:** yes, through an abstraction layer. Users fill in parameters of Cutroom's own fixed
    compositions; they never bring or edit Remotion code.
  - **On GPL-3.0:** a separate program run through its command line and files is an aggregate, not a combined
    work. Cutroom's own composition `.tsx` files import `remotion`, so keep them as a separate component under
    a permissive licence (MIT), next to the GPL code rather than inside it.
  - Do not copy `remotion-dev/skills`; it has no licence file.
- **May Cutroom ever ship Remotion?** No.
  - Its licence restricts fields of use and forbids sublicensing a derivative.
  - GPL-3.0 section 10 forbids imposing further restrictions, so Remotion cannot be inside a GPL download.
  - Its bundled ffmpeg build has a licence problem of its own.
- **Telemetry:** see section 1. Today it is off when no key is set; never pass `free-license`.

**Open point:** whether an individual-maintained, free, GPL desktop app whose users include companies of 4 or
more is an "automation" owned by the maintainer (free) or by each user. Ask Remotion in writing
(hi@remotion.dev) before shipping a Remotion feature (Q2).

### HyperFrames (Apache-2.0)

`LICENSE` is the Apache License 2.0, and npm says "Apache-2.0". Apache-2.0 is compatible with GPL-3.0, so
Cutroom may drive it and could even redistribute it, provided it keeps the NOTICE and licence text. But:
- the npm package carries GSAP files;
- it needs a Chrome binary;
- it is about 380 MB with the browser.

**Recommendation:** never put it in the installer; download it on request (section 5). It also needs Node.js
(MIT), which would be a separate on-request download (about 30 MB, about 90 MB installed) unless Node is already
present.

### GSAP ("Standard 'no charge' License", Webflow)

The exact clauses from https://gsap.com/standard-license/:
- Definitions: **"Prohibited Uses" means any implementation and/or use of GSAP Products in tools that allow
  users to build visual animations without code that encourages, induces, or materially assists in creating a
  solution that competes with Webflow's visual animation building capabilities.**
- Definitions: "Competitive Products" means "any software, tool, or service that enables users to create, edit,
  or manage animations through a visual interface or builder similar to Webflow."
- III Restrictions: you may not "Use any GSAP Products for any Prohibited Uses without prior written consent;
  Reverse engineer any GSAP Products for the purpose of creating Competitive Products; …"
- II Grant: "a non-exclusive, worldwide license to use, reproduce, display, and implement GSAP Products solely
  for Permitted Uses." "Permitted Uses" is use "on any website, web application, or digital interface".
- FAQ: "AI-generated code is not a 'Prohibited Use'". Visual tools "that don't directly compete with Webflow's
  rich animation-building capabilities" are encouraged, and if unsure, "contact us".

**Is GSAP usable at all? Not in Cutroom.**
- Cutroom is a tool that lets users build animations visually without code: keyframes, Template Studio, motion
  titles. Whether a desktop video editor "competes with Webflow's visual animation building capabilities" is
  arguable, but the risk sits with the owner.
- Separately, the grant is limited to Permitted Uses and carries a field-of-use restriction. GPL-3.0 forbids
  further restrictions, so GSAP can never be part of Cutroom's GPL distribution.
- **Verdict (the owner's rule applies):** Cutroom does not ship GSAP, load GSAP, or generate GSAP code. It uses
  the GSAP-free path below. A user who writes their own HyperFrames project with GSAP outside Cutroom is outside
  Cutroom's pipeline.

**The GSAP-free path** is proven in section 3:
- Cutroom writes the HTML itself, with CSS `@keyframes` (and WAAPI where needed). HyperFrames' own CSS and WAAPI
  adapters seek it frame-exactly.
- Variables bind with `data-var-text`, `data-var-src` and CSS custom properties, so the job page has no script.
- Cutroom never uses `init`, the registry, or `add`.
- A writer-side check refuses any job page containing `gsap`, `<script src=` or any `http(s)://` URL.

### Chrome headless shell

- **HyperFrames' browser** is Google's **Chrome for Testing** chrome-headless-shell 152.0.7977.30. Its `ABOUT`
  file reads "Google Chrome … Copyright 2026 Google LLC … See the Terms of Service at chrome://terms".
  `LICENSE.headless_shell` (2.2 MB) holds the Chromium BSD licence and the third-party notices.
- **Remotion's browser** is its own Chromium headless-shell build, 158.0.8127.2, served from `remotion.media`.
- **Sizes:** 119.5 MB download / 270 MB unpacked for HyperFrames' browser; 131 MB / 303 MB for Remotion's.

**Recommendation:** never bundle either browser. Let the engine's own `browser ensure` download it from its
official source when the user asks, and show the size first.

---

## 5. Design: driving the engines from Cutroom

The design keeps Cutroom's rules:
- AI only proposes validated commands;
- templates contain no code;
- every change is one undo step;
- exports read original media.

### 5.1 Pieces

1. **`render_engines.py`** (new, core, no Qt).
   - **Registry.** An `Engine` row holds id, display name, licence summary and URL, the install folder, pinned
     versions, the lockfile hash, the browser build, `available()` and `version_info()`.
   - **Install location.** It finds installs in an `engines\` folder in Cutroom's data folder, created only when
     the user asks; this design does not touch that folder now. In development it reads
     `C:\Users\User\CutroomEngines`.
   - **`EngineJob`.** It carries the engine id, a validated scene, width, height, fps, duration and format, and
     computes a **content key**: SHA-256 over the engine id and version, the browser build, the writer version,
     the canonical scene JSON, the hashes of the font and image files, the size, fps, duration and format.
   - **Writers** turn the scene into job files (see the scene format and writers below).
   - **`run(job, cancel_event, progress)`** follows the job lifecycle further down.
2. **The scene format** (data, no code).
   - It is a restricted, versioned JSON that `template_format.instantiate()` can produce: layers (text,
     rectangle, image, group) with boxes, colours (`#RRGGBB`), font ids from Cutroom's font list, and keyframed
     properties (x, y, scale, rotation, opacity, clip reveal).
   - Easing comes by **name** from `easing.PRESETS`, mapped to `cubic-bezier()`. Spring presets are written as
     sampled keyframes.
   - Validation reports every problem at once, like `template_format.problems()`.
3. **Writers** (Cutroom code; the only place where HTML or props are produced).
   - **HyperFrames.** `index.html` is a fixed skeleton:
     - `data-no-timeline` on the root;
     - `data-composition-variables` for text and colour;
     - one `.clip` per layer;
     - one `@keyframes` rule per animated property;
     - fonts as `@font-face` with `src: url(fonts/…)`, the files copied into the job folder, so nothing is
       fetched from Google Fonts;
     - every text value HTML-escaped and bound through `data-var-text`.

     A final guard rejects the page if it contains `<script`, `gsap`, `http:`, `https:` or `@import`.
   - **Remotion** (only if Q2 is answered yes). One fixed, Cutroom-authored composition per template family
     (MIT-licensed, shipped *with the adapter* and copied into the engine folder). Cutroom writes only
     `props.json`. Users and models never touch the `.tsx`, which is the "abstraction layer" Remotion's terms
     ask for.
4. **Import as an editable layer, render-and-replace style.**
   - A new registered command, `motion.render_with_engine(template_instance_id, engine)`, runs through
     `command_layer`. It adds the rendered `.mov` as a Source and points a clip on the track above at it in
     **one `Editor._change` (one undo)**.
   - The template instance stays in the project as the editable source of truth. Editing its values marks the
     render **stale**. Re-rendering uses the existing `project.replace_clip_media` (the stabilize and reverse
     pattern) inside one undo; the old media stays in the bin.
   - **Provenance** is stored on the Source and shown in the properties panel:
     - engine, engine version, licence and licence URL;
     - browser build;
     - content key;
     - template id and version, and the values;
     - writer version, render time, the command that made it;
     - "rendered offline: yes".
   - **Export reads the rendered master file** (ProRes 4444, the original media of that layer), never a preview
     proxy, and never re-renders through the browser at export time unless the render is stale. A stale render
     blocks export with "Re-render 1 motion layer" rather than exporting old pixels.
5. **AI.** A model can only *propose*
   `motion.render_with_engine {template_instance_id, engine: "native" | "hyperframes" | "remotion"}` or ordinary
   template-value commands. These are validated against the command catalogue and shown in the existing plan
   review. A model never writes HTML, CSS, TSX or GSAP.

### 5.2 One job's life cycle

1. Validate the scene. Compute the content key. If `<cache>\engine_renders\<key>.mov` exists and passes the
   checks, reuse it.
2. Write the job folder in the cache: `index.html` or `props.json`, `fonts\`, `assets\`, and `variables.json`.
3. Spawn the engine as a child process through the existing `background_jobs.Job` thread:
   - **Command:** `node <engine>\node_modules\hyperframes\bin\hyperframes.mjs render --format mov --fps <fps> --workers 1 --no-browser-gpu --variables-file variables.json --output <tmp>.mov`;
     for Remotion, `node …\@remotion\cli\remotion-cli.js render … --codec=prores --prores-profile=4444 --image-format=png --pixel-format=yuva444p10le --concurrency=1`
     with no `--license-key`.
   - **Environment:** a clean environment with the telemetry, update-check and skills switches from section 1,
     `HYPERFRAMES_CACHE_DIR` set, and `HYPERFRAMES_FFMPEG_PATH` / `FFPROBE_PATH` pointing at Cutroom's bundled
     ffmpeg 9.0.2.
   - **Process:** `CREATE_NO_WINDOW` and a new process group. The working directory is the job folder.
   - **Rule:** never `npx` anything at render time.
4. **Progress:** parse the engine's frame counter on stdout and report it through `Job.progress`.
5. **Timeout:** `max(90 s, 25 x duration)`. On this laptop 3 s took 28-47 s.
6. **Cancel:** on cancel or timeout, kill the whole process tree with `taskkill /T /F /PID`, because Chrome
   children outlive their parent, and delete the temporary output.
7. **Retry:** retry once, after a short wait, on the transient failures seen in section 2: `malloc … failed`,
   `Error encoding alpha frame`, `spawn UNKNOWN`, and "cannot execute the specified program". Otherwise report the
   engine's last stderr lines verbatim.
8. **Check before accepting**, with Cutroom's ffprobe:
   - the codec is prores, profile 4444;
   - the pix_fmt contains `a`;
   - frames = round(duration x fps);
   - the size matches;
   - frame 0 decodes.

   Then rename the file to its content-keyed name (the `cache_ownership` naming style, so cache pruning knows it).
9. Import or replace (5.1, item 4).

**Formats.** The cache and import format is **ProRes 4444 `.mov`**. Cutroom already exports it, and the native
decoder keeps the alpha. VP9 alpha is 50-100 times smaller (89-172 KB against 8.5-8.8 MB here), but it needs the `libvpx-vp9` decoder to keep its
alpha, so it is used only for optional web previews (Q3).

### 5.3 Native vs HyperFrames vs Remotion, per job

1. **Native (`graphics_renderer.py`) is the default for everything it can draw.** Preview equals export, it is
   live, editable and offline, and needs no download.
2. **HyperFrames** is chosen only when all of these hold:
   - the template declares a feature the native renderer lacks, such as CSS filters and blend modes, SVG paths,
     complex text layout, or HTML charts;
   - the HTML Motion engine is installed and enabled;
   - the job is not a live preview.

   If it is missing, Cutroom falls back to native when the template has a native variant. Otherwise it shows
   "This template needs the HTML Motion engine (about 400 MB). Install…".
3. **Remotion is never chosen automatically.** It is used only when the user has installed it, has confirmed
   eligibility for Remotion's free licence or holds a licence, and the template ships a Remotion variant.

The same choice is a validated `engine` argument when a model proposes it. The command checks availability and
falls back as above, saying so in the plan review.

### 5.4 What the user sees

- **Preferences > Render engines.** One row per engine shows:
  - its status: Not installed / Installed vX / Update available;
  - disk use, download size, the browser build;
  - a short licence summary with its link;
  - whether telemetry is off, and what cannot be turned off;
  - Install and Remove buttons.

  Install says what will be downloaded, from where, and how big it is before it starts. It pins versions,
  verifies the lockfile integrity, and runs with scripts disabled. For Remotion, it asks the eligibility
  question first.
- **On the timeline.** An engine layer shows a small "HTML" or "Remotion" badge and one of these states:
  - Rendering… with a progress bar and Cancel;
  - Ready;
  - Stale: "values changed - Re-render";
  - Failed: the engine's message and Retry.

  While it renders, the preview shows the native approximation, or the last good render dimmed.
- **In the properties panel:** the template values (editable), the provenance record, "Open render folder", and
  "Convert to native layers" where a native variant exists.

### 5.5 Hour estimates

| Work | Hours |
|---|---|
| `render_engines.py`: registry, environment, process run with timeout, cancel, tree-kill, retry, output check, content-key cache, provenance record | 12-16 |
| Scene format and validation from `template_format`, easing mapping | 6-10 |
| HyperFrames writer: HTML/CSS keyframes, variables, local fonts, the no-script/GSAP/URL guard | 12-18 |
| `motion.render_with_engine` command, render-and-replace, stale marking, export guard, one-undo tests | 8-12 |
| Engine manager (download on request, pinning, integrity, removal, licence text) and the Preferences page | 10-14 |
| Timeline badge, states, properties panel, progress and cancel UI | 6-10 |
| Tests: a fake engine for unit tests, plus one opt-in live smoke test outside the normal suite | 8-12 |
| **Subtotal, HyperFrames path** | **62-92** |
| Remotion adapter: a fixed MIT composition, props writer, eligibility flow (only if Q2 is yes) | 10-16 |

### 5.6 Risks

- **Memory and speed on 8 GB.** Renders failed intermittently with about 1 GB of commit memory free, and a 3 s
  render takes 28-47 s. Mitigations:
  - one render at a time with one worker;
  - render in the background with a cache;
  - never render while an export runs.
- **Network at render time.** HyperFrames fetches Google Fonts for fonts it does not have, and can rewrite GSAP
  script tags to the CDN. The mitigations are local `@font-face` files, the writer guard, and Q4.
- **Determinism.** The GPU probe changes between runs (pass `--no-browser-gpu`), and fonts differ between
  engines. The content key includes the browser build.
- **Upstream churn.** HyperFrames is 0.9.x with an "experimental v0" adapter API and releases almost daily; both
  installed versions were less than 24 h old. Mitigations:
  - pin the versions;
  - re-run the smoke test before any upgrade;
  - for releases, choose versions at least 14 days old.
- **Supply chain.** There are 127 and 386 npm packages plus a downloaded browser. Mitigations:
  - a pinned lockfile with integrity hashes;
  - `--ignore-scripts`;
  - an audit before each pin;
  - no `npx …@latest`.
- **Antivirus** may slow or quarantine a downloaded Chrome.
- **Licence drift.** GSAP's terms can change at any time ("Amendments"), and Remotion 5.0 changes its terms and
  telemetry. Re-check at every engine upgrade.
- **Remotion eligibility** sits with each user; Cutroom can inform, not enforce.

---

## 6. Open questions (a recommendation for each; does it block work?)

| # | Question | Recommendation | Blocks work? |
|---|---|---|---|
| Q1 | Make HyperFrames, GSAP-free, the optional "HTML Motion" engine, downloaded on request and never in the installer? | Yes. Native stays the default. | No (the default is in use) |
| Q2 | Offer a Remotion adapter at all? | Not now. Keep Remotion installed in development for comparison only. Before any Remotion feature, write to hi@remotion.dev asking whether a free GPL desktop editor run by an individual, used by companies of 4 or more, needs anything beyond the users' own licences. | Blocks only the Remotion adapter |
| Q3 | Cache and import format for engine renders? | ProRes 4444 `.mov` (native alpha decoding, already Cutroom's alpha export). VP9 alpha only for web previews. | No |
| Q4 | Fonts for engine renders? | Cutroom copies the chosen font files into each job and declares them with `@font-face`; never let HyperFrames fetch Google Fonts. Consider blocking the engine's network access while it renders. | No |
| Q5 | Where do engines install for users? | An `engines\` folder in Cutroom's data folder, created only on the user's request and listed in Preferences with sizes and a Remove button. | No |
| Q6 | Use HyperFrames' registry blocks (about 450)? | No: many load GSAP, three.js or CDN scripts. Use the catalogue only as a list of ideas for native or Cutroom-written templates. | No |
| Q7 | Version pinning policy? | Pin exact versions with integrity hashes; for a release, choose versions at least 14 days old and re-run the smoke test of section 2. | No |

Nothing blocks the HyperFrames path. The only blocker is Q2, and it affects only the Remotion adapter.
