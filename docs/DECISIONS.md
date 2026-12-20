# Cutroom Local - decision record

One place for every decision the owner has made about the plan after the research of 11 November 2026. Later
decisions override earlier ones. Built on 12 November 2026 from the owner's three documents:

- **P / R / S**: "Cutroom Complete Decisions, QA and Research" (decision record PDF, 12 November 2026).
- **Q**: "Complete user answers, final decisions and development instructions" (the 22-question round, 12 November).
- **X**: "Final answers to all 13 additional questions" (12 November).
- **23-38**: the additional decisions in the Q document, part 2.

Status words: **CONFIRMED** (the owner chose it), **DEFERRED** (on purpose, for later), **PENDING** (waits for a test,
an account, a permission or a fact), **PROVISIONAL** (a default the owner has not confirmed yet).

The 11 November research plan is `reports/Cutroom-Local-Research-and-Roadmap-Plan-2026-11-11.pdf`; plan version 2 is
`reports/Cutroom-Local-Plan-v2-2026-11-12.pdf`. Open questions with defaults stay in `QUESTIONS/OPEN.md`.

## Superseded defaults

| 11 November plan or earlier design | Replaced by | Decision |
| --- | --- | --- |
| Auto Edit and Vidu apply a plan into a NEW sequence, after a review list (Review First) | AI edits apply directly to the open timeline, with a lightweight recovery checkpoint before each AI edit group, full undo and versions; Review First is removed; a non-blocking "What changed and why" view is allowed | P18, Q5, X2 |
| Shorts drafted into the open project the same way as other edits | Shorts, Reels, clips and platform versions are separate editable sequences in the same project; the main edit stays safe | X2 |
| Protected Source Ranges editor switched off until six owner sign-offs | Enabled now, marked "user acceptance pending"; two obsolete sign-offs (approval invalidation, Review First run) replaced by "direct AI edit restored from its checkpoint" and "protected recitation survives a direct AI edit"; all six stay pending | X1, S05 |
| Recitation protected only after the owner accepts it in a review list | Automatic protection plus manual correction; uncertain parts highlighted | R07, X1 |
| Quran verse captions applied only after review | Inserted automatically when the match is reliable; uncertain matches stay flagged; never invented or altered | Q6, X3 |
| Translation line: none | Urdu translation always shown: Kanzul Iman (کنز الایمان), from a verified, redistributable edition, or a copy the owner imports | R06, Q7, X4 |
| Selling: LGPL FFmpeg / PyAV route (60-100 h), licence keys, merchant-of-record shop, Microsoft Store first | Cutroom is free and open source (GPL-3.0-or-later intended); no payment, licence keys, subscriptions, ads or Store packaging; dependency compatibility still checked before public release | R03, R10, Q4, 34 |
| Distribution: Store and direct download, as a person | GitHub Releases under the owner's personal name, later; private repository first | R09, Q3 |
| Crash reports never sent; a support bundle by hand | On a crash or the next launch, a sanitized local ZIP; the owner reviews it and may open a pre-filled GitHub issue or save it locally; no server, no automatic upload | R11, X8 |
| Export defaults proposed | Confirmed: "Project Name - Date.mp4" in the project folder; 1080p, 2K when the footage supports it; source frame rate; never overwrite without asking | P13, X9 |
| Paid model chosen in Model Settings | Local / Paid / Mixed chosen at the start of each video, with "Use this every time" and Advanced Settings; per-video budget in USD; pause and ask when the budget would be exceeded | P01, P02, R18, Q8, X7 |
| Key check: none | A "Test API Key" button in AI Settings, run only when the owner clicks it | Q9, X10 |
| Off-site backup: ask again | Private GitHub repository `cutroom-local` plus local backup; push once per day when something changed | R01, Q3, X11 |
| Development-only tools: ask | Allowed (test runners, Ruff, uv, scanners), never shipped | R12 |
| ONNX Runtime: try OpenCV first | Add ONNX Runtime now as an optional shared runtime, subject to benchmarking | R19 |
| Web motion engines: native only, no Remotion | HyperFrames and Remotion installed and integrated now in the development environment, through Cutroom's own interface, within their licences; an engine router picks the best tool per job | R20, Q17, X5 |
| First-run setup wizard in Phase B | The full wizard moves to final integration and packaging; development dependencies are installed and tested now | X6 |
| Failed render audit: warn | Repair automatically, check again, then warn and let the owner publish anyway with a recorded override | R21 |
| Golden projects: 4 synthetic | 5-10 golden projects from legally reusable footage (Pexels, Pixabay, Mixkit and others), each file's source and licence recorded | S01, Q13, X12 |
| Music under speech | Islamic videos get no ordinary background music by default; nasheeds where suitable and permitted; muted under Quran recitation; about -12 dB ducking while talking | R15, Q14, X13 |
| Website built by Usama in Phase D | Website deferred | R14, Q32 |

## A. Before the research report (P01-P19)

| ID | Decision | Status | Supersedes |
| --- | --- | --- | --- |
| P01 | Ask once at the start of each video or job: Local/Free only, Paid only, or Mixed/Auto, limited to connected choices; no repeated model dialogs during normal editing. Suggest the connected paid model if no free one exists | CONFIRMED | Model Settings only |
| P02 | An exhausted paid budget never falls back silently: pause the job and ask | CONFIRMED | - |
| P03 | Every AI edit (cut, caption, zoom, effect) stays editable on a full multitrack timeline with undo and redo | CONFIRMED | - |
| P04 | With no style chosen, Complete Edit decides a suitable style itself and produces cuts, captions, motion graphics, animation and grading | CONFIRMED | - |
| P05 | Saved named styles for YouTube, TikTok, Instagram, Reels, Shorts or custom projects | CONFIRMED | - |
| P06 | AI-invented trending "generative styles": backlog only | DEFERRED | - |
| P07 | Custom styles from at least 10-15 reference videos (20-25 allowed), plus images and written instructions | CONFIRMED | 8-10 references |
| P08 | Written comments win over visual examples when they conflict | CONFIRMED | - |
| P09 | Comments are optional; a style can be made from videos alone | CONFIRMED | - |
| P10 | Saved styles never change automatically; "Save as Style" makes a new style | CONFIRMED | - |
| P11 | Styles can be exported and imported as packages; missing fonts and dependencies warned | CONFIRMED | - |
| P12 | Every Complete Edit asks at the start: Preview First or Direct Final Export (no preselection); the editable project is kept either way | CONFIRMED | - |
| P13 | Direct export prefers 1080p, 2K where sensible; 30 / 60 fps from the source; no needless upscaling or 30-to-60 conversion; manual export shows all settings | CONFIRMED (details X9) | - |
| P14 | Autosave plus Save / Save As, with crash recovery | CONFIRMED | - |
| P15 | A light project file and an Export Project Package with all media; missing files and fonts checked | CONFIRMED | - |
| P16 | One active processing job at a time; an overnight queue processed in order with pause, resume, cancel, reorder and error handling | CONFIRMED | - |
| P17 | AI revises the existing timeline with specific commands instead of regenerating the project | CONFIRMED | - |
| P18 | AI timeline changes apply directly, with undo, versions and a recovery point per AI edit group; publishing still needs approval | CONFIRMED | Review First, new-sequence apply |
| P19 | The agent takes typed and spoken commands | CONFIRMED | - |

## B. The 24 research questions (R01-R24)

| ID | Decision | Status | Supersedes |
| --- | --- | --- | --- |
| R01 | Private GitHub repository plus local backup; not public yet; no keys, passwords, personal footage or model files in source control | CONFIRMED | default "ask again" |
| R02 | Product name and trademark clearance: keep a working name, decide before any public website or release; "Vidu" also unresolved | DEFERRED | - |
| R03 | Keep FFmpeg and a GPL-compatible open-source direction; private development first, public source later; closed commercial use postponed | CONFIRMED | LGPL route |
| R04 | Draft and Accurate transcription modes (small fast model, higher-quality model); benchmark, do not promise times | CONFIRMED | - |
| R05 | 2-3 shareable ten-minute recordings, short samples and verified transcripts for automated comparisons, when the owner provides them | CONFIRMED, PENDING files | "no recordings" |
| R06 | Only verified Quran text and verified translations; Uthmani default, simple Naskh available; flexible surah name / ayah number, both by default; Urdu translation always shown | CONFIRMED | "no translation" |
| R07 | Automatic recitation protection plus manual correction; uncertain sections highlighted; no partial verse cuts | CONFIRMED | "only after you accept" |
| R08 | Developer PC gets the tools it needs; released users get a first-run wizard with required and optional parts, sizes, purposes and licences, installed with permission | CONFIRMED (wizard timing X6) | - |
| R09 | First releases on GitHub under the owner's personal name; Store and website deferred; also a CLI / MCP / headless engine that compatible AI agents can run locally or on the user's own cloud | CONFIRMED | Store first |
| R10 | Completely free and open source; no price, payment or trial; business model postponed | CONFIRMED | "decide in Phase D" |
| R11 | Offer "Send crash report" at a crash or the next launch; the user inspects, redacts, sends or cancels; never automatic; no secrets or private footage | CONFIRMED (destination X8) | "never sent" |
| R12 | Development-only test, lint, dependency and leak scanners allowed; excluded from the installer | CONFIRMED | - |
| R13 | Only first-party plugins for now; third-party plugins and the sandbox deferred | CONFIRMED | - |
| R14 | Website: not now; technology and builder decided later | DEFERRED | Usama's website in Phase D |
| R15 | Islamic content: nasheeds instead of generic music; about -12 dB under speech; nasheed muted under Quran recitation; AI may look for properly licensed nasheeds online | CONFIRMED | -6 / -12 / -18 presets |
| R16 | Finish all started modules (and features that belong in them) before any new module; then deferred new work | CONFIRMED | - |
| R17 | Shorts from Bayans: faithful meaning, complete quotations and Quran citations first; the hook second; no controversy or anger optimisation | CONFIRMED | - |
| R18 | The video-start Local / Paid / Mixed choice also governs Shorts ranking; no silent paid use; pause at the budget | CONFIRMED | - |
| R19 | Add ONNX Runtime now as an optional shared runtime, subject to benchmarking | CONFIRMED | OpenCV only |
| R20 | Research and integrate several engines where lawful and useful (FFmpeg, native engine, HyperFrames, Remotion, Higgsfield connectors, open-source Higgsfield alternatives); an AI router picks the tool; free first | CONFIRMED (details X5) | native only |
| R21 | A failed export audit is repaired automatically and rechecked; if still failing, warn and allow "publish anyway" with a recorded override | CONFIRMED | warn only |
| R22 | A faster export method is accepted only when identical samples rendered side by side are equal or better; then reference tests are updated | CONFIRMED | - |
| R23 | SDR and standard grading now; deep Log / HDR support later | CONFIRMED | - |
| R24 | Smart idle precompute on mains power, off by default on battery, an On/Off setting, pause when the PC is busy; never compete with Auto Edit | CONFIRMED | - |

## C. After the 24 questions (S01-S05)

| ID | Decision | Status |
| --- | --- | --- |
| S01 | Claude Code prepares about 5-10 reproducible golden test projects from permitted footage and runs them after significant changes | CONFIRMED (sources X12) |
| S02 | Publish and schedule to YouTube, TikTok, Instagram and Facebook; multi-select; AI-written titles, captions, descriptions and hashtags per platform | CONFIRMED; Instagram / Facebook PENDING accounts |
| S03 | Publishing intent asked at the start; Approve / Publish shown when each video is finished; nothing uploaded before that, queued videos included | CONFIRMED |
| S04 | Automatic CPU / RAM / GPU / VRAM detection chooses local models; an Advanced button for manual choice; sizes and resource warnings shown | CONFIRMED |
| S05 | The six Module 5 real-recording sign-offs: the owner tests later; automated checks run first; never marked passed without the owner | PENDING |

## D. The 22-question round (Q1-Q22)

| ID | Decision | Status | Same as |
| --- | --- | --- | --- |
| Q1 | Resume development where it paused, in the order A (step 16), B (existing modules), C (new modules), D (final testing, packaging, documentation); a feature that belongs in an existing module is finished there | CONFIRMED | R16 |
| Q2 | Update the plan to version 2 with a complete coverage table; omit nothing | CONFIRMED | - |
| Q3 | Private repository `cutroom-local`; verify the real GitHub username at login; `.gitignore`; no secrets, recordings, large media or build artefacts; verify backup and recovery; claim nothing until it has worked | CONFIRMED | R01 |
| Q4 | GPL-3.0-or-later for Cutroom and its three extensions, after a dependency compatibility check; no payment, licence keys, subscriptions, shops or Store packaging | CONFIRMED | R03, R10 |
| Q5 | A lightweight recovery checkpoint before every AI edit group (no duplicated media); no Review First workflow; edits apply directly; publishing separately approved | CONFIRMED | P18 |
| Q6 | Verified verse captions inserted automatically when reliable, uncertain ones highlighted, nothing invented, protected recitation never cut, boundaries editable | CONFIRMED (rule settled in X3) | R07 |
| Q7 | Urdu translation: Kanzul Iman, authentic source, attribution, no AI paraphrase; if it cannot be bundled legally, the owner supplies an authorised copy | CONFIRMED | R06 |
| Q8 | Paid AI budget per video, in USD, no automatic monthly cap; cost estimates, live monitoring, warnings, approval before exceeding, editable or removable; local AI always available | CONFIRMED | P02 |
| Q9 | Claude credentials exist (validity unverified); ChatGPT Plus does not include API use; keep Claude, Gemini, OpenAI and local models; keys never in logs, exports, GitHub or reports | CONFIRMED; key PENDING test | - |
| Q10 | No Facebook Page, Instagram professional account or Meta developer app yet: build the architecture and setup screens, mark live integration pending, offer manual export meanwhile | CONFIRMED; live PENDING | S02 |
| Q11 | Intent at the start (export, publish now, schedule); AI prepares per-platform metadata; the finished video and metadata are shown; one final approval, then publish or schedule without asking again; platform scheduling where available, otherwise local with the PC and Cutroom running; persistent queue, status, retries, notifications | CONFIRMED | S03 |
| Q12 | Real recordings will be provided later; until then legal sample media, no untested accuracy claims, real-recording tests pending, the recordings are not to be published | CONFIRMED; files PENDING | R05 |
| Q13 | Claude Code may download free-licence footage for 5-10 golden projects (talking head, podcast, Bayan, Shorts, documentary, captions, audio, motion graphics, complex timelines), with source and licence recorded | CONFIRMED | S01 |
| Q14 | Nasheeds from the owner's folders and from suitable licensed online sources; no ordinary music in Islamic videos; muted under recitation; licences respected and recorded; approval where required | CONFIRMED (workflow X13) | R15 |
| Q15 | Crash report destination: not answered in this round (proposed: local sanitized ZIP, GitHub issue or email, user decides) | answered in X8 | R11 |
| Q16 | Claude Code finds the repositories for Imagination Studio, ComfyUI Panorama Stickers, Blocksfield, Paint a Plate, Open Higgsfield wrappers and the others; verifies ownership, licences and dependencies; marks unresolved what it cannot identify | CONFIRMED; research PENDING | R20 |
| Q17 | HyperFrames and Remotion integrated directly, not as separate apps to run by hand; Open Higgsfield and others considered; first-launch GitHub installation of permitted components; FFmpeg stays core; the best engine per operation, no redundant encodes; licences are not overridden | CONFIRMED | R20 |
| Q18 | Style learning follows the video's Local / Paid / Mixed mode; learns from videos, images, written descriptions, presets and earlier styles; local measurements always local; styles reusable, editable and named | CONFIRMED | - |
| Q19 | All fonts shown; restricted fonts carry a warning; fonts go into shared packages only where the licence allows; an alternative offered | CONFIRMED | "only licensed fonts" |
| Q20 | Export naming and resolution: proposed, not clearly confirmed in this round | answered in X9 | P13 |
| Q21 | Keep the PC awake while the queue runs, then allow sleep; progress shown; checkpoints; resume where possible; never shut down unless the user chose it | CONFIRMED | - |
| Q22 | Offline voice commands in Urdu, English and Hindi; push-to-talk by default; evaluate whisper.cpp and Vosk; components and language models offered at setup; validated commands; no always-on listening without consent; advanced model choice | CONFIRMED | P19 |

## E. The 13 additional answers (X1-X13)

| ID | Decision | Status |
| --- | --- | --- |
| X1 | Enable the manual protected-recitation editor now, marked "user acceptance pending"; keep automatic detection; mark, correct, extend or remove protection; AI never cuts protected recitation; replace the two obsolete sign-offs with "direct AI edit restored from its checkpoint" and "protected recitation survives a direct AI edit"; all six sign-offs pending until the owner approves | CONFIRMED, current work |
| X2 | Shorts, Reels, clips and platform versions become separate editable sequences in the same project, each with its own edits, captions, effects and export settings, referencing the original footage; normal AI edits go to the active timeline; no Review First; a non-blocking "What changed and why" view is fine | CONFIRMED |
| X3 | Quran verses identified from a verified source; captions inserted automatically when the match is reliable; uncertain or incomplete matches visibly flagged; manual correction; never invented or altered; recitation never removed automatically; text synchronised with the audio; Kanzul Iman translation | CONFIRMED |
| X4 | Find an authentic, legally redistributable digital Kanzul Iman; verify authenticity, permission, attribution and complete structure; store a checksum; no paraphrase. Fallback: the owner imports a legitimate copy. Never substitute another translation | CONFIRMED; permission PENDING |
| X5 | Install and configure HyperFrames and Remotion in the current development environment now, from official sources; verify licences and dependencies (GSAP); integrate through Cutroom's own interface; test; document what is installed and what stays restricted; no bundling without rights; replace GSAP if it cannot be used; do not disrupt working modules | CONFIRMED, current work |
| X6 | The full first-time setup wizard is built at the final integration and packaging stage; development dependencies are installed and tested now with temporary procedures | CONFIRMED (supersedes "wizard in Phase B") |
| X7 | Local / Paid / Mixed as proposed: Mixed uses local AI for transcription, silence, audio measurements and simple edits, paid AI for complex understanding, plans, Shorts ranking and visual analysis; per-video USD budget with estimates, monitoring and approval before exceeding; asked at each video start with "Use this every time"; changeable in Advanced Settings; style learning follows the mode | CONFIRMED |
| X8 | Crash reports through GitHub: detect crashes, build a sanitized local ZIP without keys or recordings, let the owner review it, offer a pre-filled GitHub issue or local save; no automatic upload, no server | CONFIRMED |
| X9 | Export defaults: "Project Name - Date.mp4", project folder, 1080p, 2K when the source supports it, source frame rate; manual changes, platform presets, A/V sync, project separate from output, no overwrite without confirmation, source media preserved | CONFIRMED |
| X10 | A "Test API Key" button in AI Settings: minimal request only when clicked, provider shown, key never shown, clear errors, explains when an account has no API access; secrets entered only through Cutroom's settings, never in chat | CONFIRMED |
| X11 | Push verified changes to the private repository once per day when something changed; local commits at milestones; report failures; never claim a backup before the push succeeds; verify the authenticated account first | CONFIRMED; first push PENDING |
| X12 | Find as much legally usable free footage as possible (Pexels, Pixabay, Mixkit and other reputable sources): mosques, Islamic architecture, nature, talking heads, education, documentary, backgrounds; research reusable recitation and Bayan recordings; record source, creator, licence and attribution; keep restricted media out of the public repository; continue without a Bayan asset if none is found | CONFIRMED |
| X13 | Nasheeds and Islamic audio from (1) the owner's folders, (2) approved online sources and (3) the YouTube Audio Library within its terms; research sources, show the list once for approval, then pick automatically from approved sources; ask again for a new source or different permission; record each file's source and licence; no ordinary music by default; muted under recitation; no commercial nasheeds without permission | CONFIRMED; source list PENDING approval |

## F. Additional decisions (23-64)

| ID | Decision | Status |
| --- | --- | --- |
| 23 | Existing modules first; features that belong to an existing module go there; no duplicate modules | CONFIRMED |
| 24 | Hardware detection recommends or selects local models; Advanced button; download size, memory and limits shown; no model download without approval | CONFIRMED |
| 25 | Automatic, manual, natural-language and style-based editing all work through the same editable timeline and validated command system, with undo, recovery, preview, export and reopening | CONFIRMED |
| 26 | Complete Edit handles silence, fillers, coughs, retakes, scene changes, pacing, captions, B-roll, motion graphics, audio, rendering, export and QC; results stay editable | CONFIRMED |
| 27 | Islamic editing: recognise and protect recitation, never cut essential religious content automatically, mute background nasheeds under recitation, no ordinary music by default, reliable Quran text and Kanzul Iman | CONFIRMED |
| 28 | 5-10 golden test projects compared with baselines; failures reported, expected results never silently changed | CONFIRMED |
| 29 | Only the final publishing action needs approval; metadata generated; four platforms, schedules and queues | CONFIRMED |
| 30 | Research and evaluate FFmpeg, Remotion, HyperFrames, Open Higgsfield and the others; direct integration where legal; GitHub-based installation with consent; licence and dependency records | CONFIRMED |
| 31 | A guided setup wizard (hardware, missing components, sizes, licences, permission, verified downloads, configuration, verification) | CONFIRMED; timing X6 (packaging) |
| 32 | No website development now | DEFERRED |
| 33 | Product name deferred; "Cutroom" stays the working name; trademark check before any public launch | DEFERRED |
| 34 | Free and open source; no paid licensing, subscriptions, ads or commercial distribution systems | CONFIRMED |
| 35 | Keep using the Research Lab findings; implement through Cutroom's own architecture; never run large numbers of unverified repositories or scripts blindly | CONFIRMED |
| 36 | Optimise for weak and strong PCs (caching, proxies, low-resolution preview, memory, acceleration, adaptive models); benchmark before claiming speed | CONFIRMED |
| 37 | Lightweight edit checkpoints, undo / redo, atomic saves, crash recovery, source media preserved | CONFIRMED |
| 38 | The six Module 5 sign-offs stay pending; automated checks first, a pass / fail report and instructions; never approved without the owner | PENDING |
| 39 | English captions: "رسول اللہ" -> "Rasulullah ﷺ"; "نبی کریم" / "حضور" -> "the Prophet ﷺ" (the glossary as it is; question 116, 14 Nov) | CONFIRMED |
| 40 | The Prophet's name ﷺ may be emphasised in word-by-word captions; names of Allah never (question 117) | CONFIRMED |
| 41 | The machine voice-over may say Bismillah and "Alhamdulillahi rabbil alamin"; every other verse is still refused (question 136) | CONFIRMED |
| 42 | Maps draw Kashmir by the Line of Control, the disputed area marked, no country name on it (question 141) | CONFIRMED |
| 43 | Fonts shipped with Cutroom: Noto Nastaliq Urdu (the default Urdu font), Gulzar, Noto Naskh Arabic, Amiri, Noto Sans (all OFL); installed fonts still work; Quran verse text keeps its verified Uthmani font (question 134) | CONFIRMED |
| 44 | HDR video: the natural look (today's curve) by default; the ACES 2.0 film look is a Media Bin choice (question 147) | CONFIRMED |
| 45 | The stable folder moves to the newest commit (the keys move into Windows Credential Manager); the GitHub backup push is the coordinator's choice: the private repository, scanned first, then daily (OWNER_REQUESTS 86, 93) | CONFIRMED |
| 46 | Map place names in English (question 143, 14 Nov) | CONFIRMED |
| 47 | Complete Edit makes YouTube chapters by itself (question 105) | CONFIRMED |
| 48 | Strong echo found at import: a pop-up offers Reduce Echo (question 144) | CONFIRMED |
| 49 | The folder export holds all three thumbnails (question 135) | CONFIRMED |
| 50 | Kept as they were: the people / animals switch off by default (138), the originality warnings (132), links in older videos (118), library sounds not your own in long Shorts (111), Enhance Speech Normal / Gentle (145), Reframe follows the speaker (131), the watermark off by default (15); YouTube Audio Library credits to be added (OWNER_REQUESTS 94) | CONFIRMED |
| 51 | Quran and nasheeds: no generated holy places; part verses show the whole Kanzul Iman line, shortened by hand to the recited part when needed (words only removed); a Quran font after a licence check; a Short is stretched to hold a whole recitation; nasheeds from any licensed source plus his folders; a long talk's background nasheed very low and paused during recitation; Reduce Echo may be offered on recitation (14 Nov, third round) | CONFIRMED |
| 52 | Publishing: uploads stay Private; title and caption languages asked at a video's start; thumbnails with and without a face; Shorts linked to the main video, one a day; 1440p only from a 1440p+ source; a WhatsApp preset; ask before ticking 'altered or synthetic'; no auto-dub reminder | CONFIRMED |
| 53 | Voice: a Record Voice-over button; his own AI voice later from his recordings (never Quran, always marked) | CONFIRMED |
| 54 | Cloud transcription of a Paid video's audio: a per-video choice, off by default | CONFIRMED |
| 55 | Agents: free / local first; a heavy job shows one summary (time, AI credit estimate) and runs after one approval | CONFIRMED |
| 56 | Export: under-1080p recordings enlarged to 1080p; finals in best quality (hardware for previews); the RNNoise model ships; an RTX 2060 laptop is coming (plan NVIDIA paths) | CONFIRMED |
| 57 | AI budgets unchanged; a shared 'AI brain' for all his tools is under consideration (advice given; no change yet) | PENDING |
| 58 | Remotion allowed for his own use (licence notice before a public release); the Blender trailers kept for local tests; his Bayans are mostly his own recordings | CONFIRMED |
| 59 | Kanzul Iman downloaded from Tanzil for his own use (checked, credited; not bundled in a public download); Hafs only; the channel is monetised; three Bayans may be the Urdu test (14 Nov, rounds 4-5) | CONFIRMED |
| 60 | A vocal separator removes background music, automatic and by hand; nasheeds cut or looped at phrase ends; generated nature sounds allowed (nothing musical) | CONFIRMED |
| 61 | Face AI (eye contact, lip-sync, avatars) only after asking and only when professional; AI-voice dubbing after translated captions | CONFIRMED |
| 62 | Fillers heard start ticked; Even Out Speakers on speech only; the Recitation profile applied by itself on protected recitation; sharper 1:50m maps downloaded (14 Nov, 20 more) | CONFIRMED |
| 63 | English caption tracks show verses in Kanz ul Iman's English rendering (licence first; the reference until then) | CONFIRMED |
| 64 | One-click Instagram / Facebook upload after approval, once his Meta accounts exist (OWNER_REQUESTS 87); half-price batch and voice-over in Mixed wait for the AI brain decision | PENDING |
| 65 | 15 Nov 2026 (question 167, after the RTX 2060's Studio driver 621.24): final exports use the NVIDIA card (NVENC) by default when this PC's test passes - measured better picture (VMAF 99.7 vs 97.6), about 2x faster, files about 40 % bigger; replaces R40's "final exports: software". Upload master, WhatsApp, ProRes and sound-only stay on software; any export can untick it | CONFIRMED |
| 66 | 15 Nov 2026 (question 166): for faster animated titles the picture may change a tiny bit - (a) titles drawn at the export size instead of the sequence size and shrunk; (b) a plain size "pop" without turning done by a resize instead of the warp; the preview-vs-export tolerance still applies | CONFIRMED |
| 67 | 16 Nov 2026 (question 189, the owner: "whatever you think is best according to your training session"): text behind the speaker follows the training batch (55 pro Shorts used it up to 6 times) but measured: in motion Shorts / talking-head motion styles at most 3 times a minute, only on key moments (the hook headline, a number, a key word), at least 8 s apart, never over recitation; calm Bayan and reminder styles keep it once, on the title | DECIDED (coordinator for the owner) |
| 68 | 16 Nov 2026 (question 189's music part, the owner for his video IMG_7188 edited like training video b1v03: "yes you can add music on this"): a video that is NOT Islamic content may get a music bed when the owner asks for it (ducked under the voice, a licence that allows a monetised video, the credit recorded); Islamic videos, recitation and nasheeds keep the no-music rule | DECIDED (owner) |
| 69 | 17 Nov 2026 (OWNER_REQUESTS 125): Vidu is ONE agent (the planner and the memory are its parts, not two agents), with ONE chat window - the "Vidu" panel - where the owner types his instruction (which video, style, length, output); everything easy to find | DECIDED (owner); name chosen by the coordinator |
| 70 | 17 Nov 2026: Vidu does NOT ask the owner questions while it edits ("an automatic video editor asking me does not make sense"): what it is unsure about it asks the model (Qwen or Claude) and decides | DECIDED (owner) |
| 71 | 17 Nov 2026: Claude is used through the Claude Code CLI (the owner's subscription), not through the API; Qwen (Ollama, on this PC) is the default engine; the owner picks "Claude (CLI)" himself when he wants it | DECIDED (owner) |
| 72 | 17 Nov 2026: Vidu knows every Cutroom tool and uses them by meaning, building new things from them (the fix prompt's Phase 4.1 registry is the base) - tools Vidu never uses have no purpose | DECIDED (owner) |
| 73 | 17 Nov 2026: "no API" - Vidu never uses an AI that bills each request through an API key: its chat offers the models on this PC and Claude (CLI) only. The chat's AI choice answers the video's mode (Qwen: Local; Claude (CLI): Paid at $0) | DECIDED (owner); removing the API-key providers from the whole app: QUESTIONS/OPEN.md 198 |
| 74 | 17 Nov 2026 ("2wu claude cli kay zariye question, pooch ly" / "your choice"): an edit from the chat asks the owner nothing at its start. Preview or Export comes from his words; words that may mean either go to the AI he chose (Claude (CLI) or Qwen); otherwise Preview | DECIDED (owner; the details were left to Cutroom) |
| 75 | 17 Nov 2026 (OWNER_REQUESTS 127): with Claude (CLI) the edit is designed by Claude first - the look, captions, colour, voice, which animations on which line, the opening title and tool steps by name - and Cutroom follows that design; the word rules are the fallback for the small local model | DECIDED (owner's idea) |
| 76 | 17 Nov 2026: when the owner chooses Claude (CLI), Qwen is not used at all ("leave the qwen for now"); Claude looks at the frames itself through its Read tool, on copies in its own empty folder | DECIDED (owner) |
| 77 | 17 Nov 2026: Vidu and Complete Edit (Auto Edit) are ONE: one Vidu panel (Tools, Inbox, Rules, Memory, Improving, Why) with the chat as the one way to start or change an edit; Vidu always plans with an AI (Claude CLI or Qwen) and uses the brain and memory as it needs | DECIDED (owner) |
| 78 | 17 Nov 2026: the mistakes the owner points out in the chat are kept as guidelines every later plan follows; the generic animations of his bad IMG_7188 edit (word pops, light sweeps, glowing icons, sparkles) are not used by Vidu; Cutroom's own llama.cpp model is hidden (its files deleted from his PC) | DECIDED (owner) |
| 79 | 17 Nov 2026: Vidu must know and use every technology Cutroom has (Remotion, HyperFrames, the Lottie libraries, picture and sound tools) by itself, when it fits; Remotion / HyperFrames only where they fit (about 1.5 min a render); Drift-Assets and useAnimations downloaded; a Remotion version of a b1v03 piece is used when it looks better than Cutroom's own drawing | DECIDED (owner) |
| 80 | 17 Nov 2026: the order of work while he is away: Vidu's self-check (it looks at its own frames and fixes mistakes), then Remotion / HyperFrames in Vidu, then picture tools, then sound tools; tested on IMG_7188 and training videos, on copies | DECIDED (owner) |

## Pending: owner or external

| Item | What is needed | Blocks |
| --- | --- | --- |
| Real recordings | 2-3 ten-minute recordings (and short samples, transcripts) from the owner | Urdu accuracy numbers, the Bayan golden project, the six sign-offs |
| Meta accounts | A Facebook Page, a linked Instagram Business / Creator account and an approved Meta developer app | Live Instagram and Facebook publishing (manual export works meanwhile) |
| YouTube and TikTok approvals | YouTube API verification and TikTok app audit | Public uploads (private uploads and folder packages work) |
| Claude key | The owner clicks "Test API Key" in Cutroom once the button exists | Knowing whether paid AI works |
| Six Module 5 sign-offs | Hands-on tests by the owner on real recordings (two replaced, see X1) | Marking those capabilities verified |
| Kanzul Iman permission | A digital edition whose terms allow redistribution, or a copy the owner imports | Bundling the translation |
| Nasheed sources | The owner approves the researched source list once | Automatic nasheed selection from online sources |
| Daily GitHub push | Public repository: https://github.com/Muhammad-Usama-Sajid/cutroom-local (a clean snapshot; history scanned with gitleaks, no secrets). | Off-site backup |
| Product name, website | Deferred by the owner | Public release |
| Tool repositories | Imagination Studio, ComfyUI Panorama Stickers, Blocksfield, Paint a Plate, Open Higgsfield wrappers: to be identified by research; unresolved until verified | The engine router's optional providers |
| 81 | 20 Nov 2026: **Claude is the boss, Cutroom is the worker.** Claude (through the Claude CLI) gets everything Cutroom knows about the video and EVERY tool, animation, template, caption style, look, sound and stock source, plans the whole edit and instructs; Cutroom carries it out. Cutroom may refuse a step only for the owner's safety rules (Quran / recitation, content policy, nothing on the face) and then sends it back to Claude to plan again - never a silent drop. The owner: "if we don't tell it all our tools, how will the work happen - this is the biggest fault" | the owner in the chat, 20 Nov |
| 82 | 20 Nov 2026: Cutroom fetches stock by itself, as decided in X12 / X13: B-roll, icons, music and sounds from free libraries (Pexels, Pixabay, Openverse, Iconify, Freesound...), the licence and credit recorded; the owner never has to supply them per video ("if I have to do all this I would not make Cutroom") | the owner in the chat, 20 Nov |
| 83 | 20 Nov 2026, the owner's reply to "What Vidu Really Uses": he adds free Pexels / Pixabay keys (Freesound not now); Vidu places B-roll directly with undo, every stock file passing the content check and his Islamic rules first; Vidu uses Enhance Speech on talk, never on recitation; "Islamic video" switches on by itself when a verse, hadith or dua is found, and says so - BEFORE sound effects, transitions or music are switched on anywhere; caption speed 17 characters a second (the rule and its text agree); Claude requests and tokens measured per edit, a lighter Claude model for the small questions, Opus for the design and the review; the Brand Kit (intro, outro, watermark) when he asks. Changes to the order: no fill of every quiet 3 s - a graphic only where the words call for it, Claude chooses, the style and his words set how many ("calm, minimal" may have very few); the review loop (Claude watches the export, up to 3 rounds) and "What Vidu used" before stock, music, effects and templates; Claude sees the whole video (a contact sheet) before it designs; HyperFrames connected now; the goal is the right tools, not more commands - find why tools are never chosen and fix that; a failed tool call goes back to Claude once and the failing tools' notes are fixed | his reply, 20 Nov |
| 84 | 21 Nov 2026: **take every good idea of the Nafay 3D skills and Style Library** (nafay3d.com; "our is a flop piece and his is amazing", "I dont want to leave any good thing"). He gave an email to unlock the Style Library; its 62 styles (prompts, reference files, previews) are his local copy in D:\projects\Cutroom-Research\nafay3d-2026-11-21 - used for HIS OWN videos as the site allows ("free to use for your own videos"), read by Cutroom from that folder at run time, never copied into Cutroom's code or git (no licence was given for the code). Cutroom's own engine, contract, checks and wiring are written by us from the ideas (docs/research/nafay3d-study.md): Claude writes each video's animation as code in one chosen style, timed to his words, with a synced sound score, checked on stills before the render; a style can be cloned from a screenshot | the owner in the chat, 21 Nov |
| 85 | 2-4 Dec 2026, his marks for proof run 4 (none above 4/10): "things were put in, but not smartly", "awkward zoom in zoom out", "captions cut", "captions in 2 lines", "a third caption at the top", "the fonts are not good". Then: **"act like a professional video editor operating Premiere Pro or After Effects; Vidu is your agent; you decide what the edit needs and order Vidu"** and "our video editor has all the tools; it just needs a professional operating it". Rules from this: captions one line, 1-3 words; no other text repeats his spoken words (only the opening headline); zooms only on the strongest words, chosen by the editor (Claude's design), calm and between words; a graphic only where the words name something to show - never to fill time; one heavy clean font. Written as knowledge/pro_editor_guide.md, which Claude reads when it plans and when it reviews. Also (pasted note, 4 Dec): Cutroom's own renders use the tested encoder (NVENC) at normal priority, as Export Media | the owner in the chat, 2-4 Dec |
