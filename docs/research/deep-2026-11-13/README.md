# Deep research of 13 November 2026 - the combined report

This joins the seven research reports in this folder into one answer. The owner asked for two things: (1) what can
make Cutroom Local a high-end, innovative editor, what it lacks, and which new technologies it does not use yet;
(2) which paid services for about $10-20 a month give the most value, connected only if the user wants, with
everything still working free.

How to read it. Each fact comes from one of the reports (01-07); the reports hold the web links. "Unverified",
"reported" and "not re-checked" marks are kept. Where reports disagree, this report says so. No code was changed.

---

## 1. The answer in one page

### Where Cutroom is already ahead (with evidence)

- **Urdu and Arabic.** Descript, Premiere, Final Cut and OpusClip cannot transcribe Urdu or Arabic. OpusClip
  supports no right-to-left language. Resolve has Arabic only through a beta Studio add-on. Cutroom has offline
  Whisper with Urdu / Arabic spelling folding and real right-to-left shaping (01).
- **Quran verse captions** from Tanzil with protected recitation: no commercial editor has this (01). The closest
  open tool, Quran Caption, is non-commercial (CC BY-NC) and has no edit protection (06).
- **A free MCP server.** Resolve's is Studio-only ($295) and needs 16 GB of graphics memory for its AI; Adobe's comes
  in 2027; OpusClip's is on the $29 plan (01, 04). Cutroom's one small, validated command layer is safer than the
  100-340 tools others ship (04).
- **The Watch pass** (checking the exported file): no product surveyed has it, and the Timeline-Bench study says this
  is what agents lack (01, 04).
- **A per-video USD budget** with an estimate before each paid request; others show credits after use (03, 07).
- **Torch-free model delivery** with checked ONNX downloads; Kdenlive 25.08.3 still fails with "No module named
  torch" (02).
- **Engine**: hardware encoders tested on real frames; bit-exact preview and export; the bundled FFmpeg 9.0.2 already
  has libplacebo, Vulkan, D3D12, QSV / NVENC / AMF, SVT-AV1, whisper with VAD and libvmaf (05).
- **Faithful Shorts** (R17) and **Islamic audio rules in code**; OpusClip's main complaint is clips out of context
  (01, 06).

### The 5 most urgent gaps

1. **Publishing rules are out of date.** Since 2 November 2026 YouTube lets unverified apps upload public videos, and
   a missing privacy status now means **public**. Shorts can have custom thumbnails (3 November); thumbnails may be
   50 MB. Cutroom still says "private until the audit" and "2 MB", sends no AI-disclosure flag, and does not know the
   60-second Content ID rule for Shorts (04, 06).
2. **What Cutroom knows is not used for growth.** It has topic boundaries, verse ranges and each Short's source time,
   but chapters come only from hand-placed markers and Shorts are not linked to the full Bayan (04, 06).
3. **Recitation and mosque audio.** No sound profile treats recitation gently; the planned "Enhance speech" uses
   DeepFilterNet, last released in 2023 (02); nothing removes room echo (05).
4. **No caption translation.** Urdu to English is the biggest reach gain, and the big editors cannot do it (01).
5. **Agents cannot finish a video.** The MCP server returns plain text only, without annotations; an agent cannot
   transcribe, find Shorts or export (04). Paid keys are spread over three places with no "Connections" page (07).

### What to do this week

- **Code (wave 1, section 4, all small and free):** YouTube catch-up and three policy checks; model and price table
  refresh; MCP annotations and structured output; chapters from the transcript; the recitation sound profile;
  hardware HEVC export and an "Upload master" preset.
- **The owner, no code:** in YouTube Studio set automatic dubbing to "Publish manually", so recitation is never
  machine-dubbed. If the channel is not in the Partner Programme and is near the bar, apply before 31 January 2027;
  the bar doubles on 1 February 2027 (06). Answer questions 1-8 in section 6.

---

## 2. The top 25 improvements

Ranked by value to this owner divided by effort; urgent correctness items first (1-4). Effort: S under 1 day, M 1-5
days, L over 5 days. "Paid-opt." = a free path exists and a paid service can improve it.

| # | Improvement | Report | Gap today | Licence | Hardware / cost | Effort | Value | Free / paid |
|---|---|---|---|---|---|---|---|---|
| 1 | **YouTube rules catch-up**: public and `publishAt` uploads without the audit; always send `privacyStatus`; Shorts thumbnails; 50 MB; new quota; OAuth screen "In production" so sign-in does not expire weekly | 04, 06 | README / platforms.py: private until audit, 2 MB | Own code | None | S | Very high | Free |
| 2 | **Pre-publish policy checks**: `containsSyntheticMedia` / TikTok `is_aigc`; Short over 60 s with uncleared audio; auto-dubbing reminder for recitation | 06, 03 | No disclosure; no 60 s rule | Own code | None | S | Very high | Free |
| 3 | **Model and price table refresh**: add Gemini 4 (Carbon / Argon double on 1 Dec 2026); one dated list of retired ids (Imagen 4, Veo 3.1 preview, Omni 1.1 on 3 Dec, gemini-2.5-flash-image Mar 2027, whisper-1 Feb 2027 reported); Asset Hub takes the *first* image model listed - prefer a current one | 03, 07 | No Gemini 4 in ai_budget; no retirement message | Own code | None | S | High | Free |
| 4 | **MCP hygiene**: annotations, `structuredContent` + `outputSchema`, fixed tool order, transcript text marked "data, not instructions" | 04 | Plain text only | Own code | None | S | High | Free |
| 5 | **Chapters and quotes from the transcript** (topic boundaries + surah / ayah ranges) | 04, 06 | Hand-placed markers only | Own code | CPU, seconds | S-M | Very high | Free |
| 6 | **Recitation-safe sound profile**: no gate or de-reverb, mild denoise, gentle de-esser, slow compressor | 05 | Recitation cleaned like speech | Own code | CPU | S-M | High | Free |
| 7 | **Hardware HEVC / AV1 export**, operation-tested, "Fast export" switch | 05 | H.264 only | FFmpeg (shipped) | Measured: hevc_qsv 7.7x faster than x265; h264_qsv 1.9x, about 1 VMAF lower | S | High | Free |
| 8 | **Caption translation** Urdu <-> English with an Islamic glossary; two-line captions; Quran never machine-translated | 01, 07 | Deferred P3 | IndicTrans2 MIT, or any LLM | Local 4B or cloud, about $0.01-0.10 a Bayan | M | Very high | Free + paid-opt. |
| 9 | **Automatic keyword emphasis** in word captions, right-to-left safe | 01 | Choice of words missing | Own code | CPU | S-M | High (Shorts) | Free |
| 10 | **Connections page**, secret store, unit-price ledger (section 3) | 07 | Keys in three places | Own code | None | M | Very high (enabler) | Free code |
| 11 | **Enhance speech via sherpa-onnx**: GTCRN instant, DPDFNet 48 kHz or MossFormer2 quality, "Mix" slider; retargets C14 | 02, 05, 01 | DeepFilterNet planned; RNNoise needs a file the owner must find | GTCRN MIT; MossFormer2 Apache-2.0; DPDFNet weights: check | CPU | M | High | Free |
| 12 | **Second ear for recitation**: NVIDIA Arabic FastConformer CTC (390 h Quran in training; 6.6-7.6 % WER on EveryAyah) + Tilawa's "locked / ambiguous / lost" idea | 02 | Whisper alone; many "uncertain" | CC-BY-4.0 (attribution); Tilawa MIT | CPU, int8 about 89 MB | M | Very high | Free |
| 13 | **Local vision on 8 GB**: Qwen3.5 2B / 4B | 02 | Vision only from 12 GB | Apache-2.0 | 2B about 2.7 GB (third-party) | S-M | High | Free |
| 14 | **Urdu transcription test**: whisper turbo + an Urdu fine-tune (licence to check) + 10-minute golden test; same harness compares paid services | 02, 07 | Stops at medium; no measurement | Whisper MIT | CPU, about real time (estimate) | S-M | High | Free + paid-opt. |
| 15 | **Job tools for agents** (transcribe, verses, Find Shorts, export, Watch pass) with job ids, one heavy job at a time | 04 | Agent cannot finish a video | Own code | As the jobs | M | Very high | Free |
| 16 | **MCP eyes, prompts, setup**: frames as images, dry-run diff, slash-command prompts, rules as resources, "Connect Claude" + skill pack | 04, 01 | Text only; no setup | Own code | CPU | S-M | High | Free |
| 17 | **Internal-linking pack**: "Full Bayan from 12:34" in each Short; Shorts listed under the long video; series playlists with Part N links; `localizations` | 06, 04 | Source of each Short known but unused | Own code; `youtube.force-ssl` | None | M | High | Free |
| 18 | **Upload caption tracks** (Urdu, English, exact verse text) | 04, 06 | Burned in only | Own code | 400 quota units each | M | Medium-high | Free |
| 19 | **"Save this edit as a skill"** | 01 | Style skill only | Own code | None | S-M | High | Free |
| 20 | **"Upload master" preset** (YouTube's page: H.264 High, closed GOP, AAC 384 kbps, BT.709, faststart; -1.5 dBTP; 1440p option, benefit unverified) | 05 | None | - | None | S | Medium | Free |
| 21 | **Thumbnail composer**: best frame + Nastaliq / Arabic / English text drawn by Cutroom + Brand Kit; three different variants; phone-size check; 9:16 cover | 06, 07 | Only a frame | Own code; Noto Nastaliq OFL | CPU; optional background $0.034-0.067 | M | High | Free + paid-opt. |
| 22 | **Gemini "one key" pack**: whole-video watch (picture + sound); narration voice (Gemini TTS, ElevenLabs v3, Azure F0 free); refuses Quran text in TTS | 07, 02 | No TTS; 8 stills | Provider terms; Indic Parler-TTS Apache-2.0 local | About $0.26 per video hour; TTS about $0.81 per hour | M | High | Paid-opt. |
| 23 | **Originality guard**: warns when a video looks like the last 10-20, when most sound is someone else's, or too many Shorts a day | 06 | Nothing; YouTube's rule is channel-wide | Own code | CPU | M | Very high | Free |
| 24 | **Mosque de-reverb (WPE) + room-tone fill** | 05 | No echo removal; dead silence at cuts | nara_wpe MIT | CPU (mono use needs a test) | M | High | Free |
| 25 | **Islamic generation gate, then a generation adapter** (Omni / Nano Banana, 360p drafts, provenance, disclosure) | 03 | Nudity check only; "Generate" P3 | Own code; cloud terms | Cloud; Omni $0.02/s 360p, $0.07/s 720p | M + M | High (gate first) | Paid-opt. |

**Just outside the top 25:** analytics retention lane (04 says M, 06 says L); "Release Kit" registry that marks
chapters / Shorts / texts stale after a transcript edit (04, M-L); one-click Auto Colour (01, S); music removal with
an MIT Mel-Band RoFormer checkpoint (02, M, overnight); pyannote segmentation-3.0 for speaker turns (02, S-M);
nasheed fit-to-length (01, M); Quick Sync decode for proxies (05, measured 1.47x); HDR / Log through a baked OCIO
LUT (05, measured 2.4x faster); UT Video intermediates (05, 2.4x faster, 1.8x bigger); an agent benchmark (04);
B2 backup and an OpenRouter preset (07); a headless night runner (04); voice-over recorder and VST3 via pedalboard (05).

**Changes to planned Phase C items:** C14 retarget to sherpa-onnx models (rank 11). C9 semantic index (semantic_index.py
and broll.py are being written): add MCP search, keep face search off, multilingual-e5-small / BGE-M3 (MIT, not
re-checked) for Urdu meaning search, generation only as the last B-roll fallback (01, 02, 03). C11 Object Mask:
EfficientTAM (Apache-2.0) on a GPU, keyframes plus tracking on CPU, SAM 3 only as an optional download (02). C12:
add a cloud remove button beside Clean Plate (03). C15: segmentation next (02). C20: baked LUT first (05). P3 caption
translation: lift into Phase C (01).

---

## 3. The paid add-ons

### The recommended bundles

| Bundle | Monthly | Contains |
|---|---|---|
| **$10** | $10 | Gemini API, prepaid: plans, whole-video watching, thumbnails, voice, translation |
| **$15 (recommended)** | about $16 | Gemini $10 + ElevenLabs $5 pay-as-you-go + Deepgram's free $200 credit (then Groq $0.04 an hour) + Backblaze B2 about $1 |
| **$20** | about $20 | $15 bundle + $5 generated B-roll for documentaries (only after the Islamic gate) |

Prepaid wherever possible: a prepaid balance is a hard limit outside Cutroom, which fits P02 ("never overspend
silently"). Gemini also has monthly spend caps per project (07).

### What each dollar buys (07, Gemini 3.8 Flash prices of 13 November 2026)

| Spend | Buys |
|---|---|
| $2.80 | About 40 Auto Edit plans of one-hour Bayans |
| $2.80 | About 10 whole-video watch passes of one hour |
| $2.00 | About 30 thumbnail pictures |
| $1.62 | About 2 hours of narration voice |
| $0.40 | Titles, descriptions, hashtags, translations |
| $5 ElevenLabs | About 60-70 minutes of premium Urdu / Arabic / English narration |
| $1 B2 | About 100-150 GB of backup |
| $5 B-roll | About 14 clips of 5 s at 720p (Gemini Omni 1.2) |

Warnings:
- Gemini 3.8 Flash doubles on 1 January 2027, so $10 then buys about half; Flash-Lite stays cheaper (07).
- The default $1.00 per-video budget buys about 14 s of 720p video or about 30 pictures (03).
- **The reports disagree on Veo.** 07 lists "Veo 3.1 Fast through the Gemini key" (reported, September). 03 read
  Google's deprecation page: the Veo 3.1 preview ids were shut on the Gemini API on 22 October 2026. Trust 03; use
  Gemini Omni 1.2 as Google's video route.
- Image model names differ (03: "Nano Banana 2.1"; 07: "Nano Banana 2 / 2 Lite / Pro"). Re-read the price page.
- Urdu quality of every paid voice and transcription service is **unverified**; vendor numbers even contradict
  themselves (07). Test on the owner's own lines first.
- The ElevenLabs Free plan is not licensed for commercial use (07).

### Free fallback for every feature

| Feature | Free path (always works) | Paid switch-on |
|---|---|---|
| AI brain | Local Qwen (Qwen3.5), rules planner | Gemini, Claude, OpenAI, OpenRouter |
| Transcription | Local Whisper (turbo, Urdu fine-tune) | Groq, Deepgram, ElevenLabs Scribe, Soniox, Gemini - text aligned on the PC |
| Seeing the video | 8 stills, contact sheet, local Qwen3.5 | Gemini whole-video watch |
| Voice | Record it yourself; Azure F0 (500 000 characters a month, Urdu voices); Indic Parler-TTS (slow) | Gemini TTS, ElevenLabs |
| Translation | Local LLM or IndicTrans2 | Paid LLM with glossary |
| Thumbnails | Template from the best frame | Generated background |
| B-roll | Own library, free stock, push-in on a still | Omni, fal.ai, Runway (after the gate) |
| Voice cleanup | GTCRN / DPDFNet / RNNoise / WPE | ElevenLabs Voice Isolator ($0.12 a minute) |
| Backup | Local copy | Backblaze B2 / Cloudflare R2 |
| Publishing | YouTube Data API (free) | - |

### The "Connections" design

**One page** (Settings > Connections, also opened from Model Settings and the extensions), grouped: AI brain,
Speech to text, Voice, Pictures and video, Translation, Backup, Publishing. Each row shows what the service switches
on; a Free / Free credit / Paid badge with the dated price; **Connect** and **Test** (one free call, failures in
plain words as in 9ca2fe7); the **balance** where the provider reports one (for Gemini, a link to the AI Studio
spend page); **what leaves this PC** (text / audio / frames / whole video, with the existing one-time consent);
**Disconnect**.

**Connect to switch on.** With no key, a command shows its free path, never an error. Every paid command in menus
and in the MCP catalogue has a "$" mark and an estimate in its tooltip.

**Keys in Windows Credential Manager.** One generic credential per secret, named `Cutroom/<service>/<account>`; the
owner can see and delete them in Windows' Control Panel. Limit 2 560 bytes per credential, so store only the refresh
token, not a long JSON record (07). Open question 28 still defaults to DPAPI, and 07 says either works; question 1
below asks the owner to confirm. Keys never go into projects, style packages, the job journal, logs, MCP answers or
crash reports: add the key shapes (`sk-ant-`, `sk-`, `sk-or-v1-`, `AIza`, `gsk_`, `r8_`, 32-40-character hex, fal's
`id:secret`) to the crash-report sanitizer, with a test that fails if a stored secret appears in a saved project or
crash ZIP. No key ships inside Cutroom.

**Cost meter tied to the per-video budget.** Extend `ai_budget.Price` with dated **unit prices** (per audio hour,
per 1 000 characters, per picture, per video second, per minute), with `later` price changes. Every paid action goes
through `Guard.before()` / `Guard.after()` and the video's ledger, with a line per kind (brain, transcription, voice,
generation) inside the one budget. Unit work is estimated exactly. Results are cached by content hash, so an undo or
crash never costs twice. Every generated file gets a provenance record. The MCP server never starts paid work unless
the video is Paid or Mixed and the budget allows. A retired model gives one plain sentence and offers the replacement.

---

## 4. Proposed build order

**Name:** plan v2 already uses D1-D7 for packaging ("was Phase D"), so this report calls the new work **Phase E
(research additions)**; some items go into Phase C (section 2).

**Rules for parallel helpers:**
- In each wave, every batch owns its files; no two batches in a wave edit the same file.
- Shared registration files (`command_catalog.py`, `command_fixtures.py`, `ui_command_catalog.py`, `main_window.py`,
  `auto_plan.py`, `media_engine.py`, `CAPABILITY_REGISTER.csv`, docs) are edited by **one integrator step at the end
  of each wave**.
- Each batch runs its own tests; the full suite runs once per wave, one at a time (8 GB rule).
- Some files are already changed in the working tree (`release_panel.py`, `docs/MCP.md`, `media_engine.py`,
  `learn_panel.py` and others). Commit that work before a batch starts on them.

### Wave 1 - this week (S, free)

| Batch | Work (rank) | Files |
|---|---|---|
| A | YouTube catch-up, policy checks (1, 2) | `extensions/publishing/platforms.py`, `release.py`, `release_panel.py`, `checks.py`, `README.md`, tests |
| B | MCP hygiene (4) | `mcp_server.py`, tests |
| C | Price and model table, retirement list (3) | `ai_budget.py`, `extensions/asset-hub/hub.py`, tests |
| D | Chapters and quotes (5) | new `chapters.py`, `tests/test_chapters.py` |
| E | Recitation sound profile (6) | `audio_cleanup.py`, `sound_panel.py`, tests |
| F | Hardware HEVC, Fast export, Upload master (7, 20) | `hardware.py`, `export_defaults.py`, `export_dialog.py`, tests |

### Wave 2 - next two to three weeks (M)

| Batch | Work (rank) | Files |
|---|---|---|
| G | Connections, Credential Manager, unit prices, sanitizer (10) | new `connections.py`, `connections_panel.py`, `secret_store.py`; `ai_budget.py`, `ai_providers.py`, `crash_report.py` |
| H1 | Enhance speech via sherpa-onnx (11) | new `speech_enhance.py`; `audio_cleanup.py` |
| H2 | Second ear for recitation (12) | `forced_aligner.py`, `quran_match.py` |
| H3 | Speaker segmentation (optional) | `speakers.py` |
| I | Caption translation, keyword emphasis (8, 9) | new `caption_translate.py`, `caption_emphasis.py`, glossary file; `subtitles.py`, `captions_panel.py` |
| J | Qwen3.5, whisper turbo, Urdu test harness (13, 14) | `ai_local.py`, `ai_local_ui.py`, `transcription.py`, new `asr_bench.py` |
| K | Agent jobs, MCP eyes / prompts, Connect Claude (15, 16) | `mcp_server.py`, `cutroom_cli.py`, `headless.py`, new skill-pack folder |
| L | Internal linking, series, localizations, caption tracks (17, 18) | `extensions/publishing/platforms.py`, `release.py`, `publishing.py`, new `linking.py` |
| N | Save an edit as a skill (19) | `skills.py`, `learn_panel.py` |

The renderer side of emphasis (`media_engine.py`, `graphics_renderer.py`) goes to the wave-2 integrator.

### Wave 3 - after wave 2 (M, mostly paid-optional)

| Batch | Work (rank) | Files |
|---|---|---|
| M | Gemini one-key pack, voice with Quran refusal (22) | `ai_providers.py`, `vision.py`, new `voice_generate.py` |
| O | Thumbnail composer (21) | `thumbnails.py`, `extensions/publishing/publishing.py`, a data template |
| P | Originality guard (23) | `extensions/publishing/checks.py`, new `originality.py` |
| Q | WPE de-reverb, room tone (24) | new `dereverb.py`; `pause_cleanup.py`, `audio_cleanup.py` |
| R | Generation gate, then adapter (25) | `content_policy.py`, new `generate.py`, `asset_library.py` |

**Wave 4 - later:** the "just outside" list, grouped by file the same way.

---

## 5. Things to avoid

**Licences** (not usable, or only an optional download the owner accepts):
- Non-commercial: the `Muno459/fastconformer-quran` fine-tune (NPL - use NVIDIA's base), DiariZen weights,
  reverb-diarization-v1, CoTracker 3, MatAnyone 2, jina-clip-v2, MobileCLIP2, XTTS-v2, F5-TTS, MMS-TTS, Fish /
  OpenAudio, MMAudio weights, ProPainter, FLUX.2 klein 9B, Quran Caption code (ideas only), NLLB / SeamlessM4T (from
  memory, verify).
- Extra limits or not open source: SAM 3, LTX-2 weights, Stable Audio Open, HunyuanVideo / FramePack (EU, UK, South
  Korea excluded), LFM2-VL, EmbeddingGemma, WanGP, SkyReels, n8n, VEED's renderer.
- Unclear: MiniMax-Remover, Resemble Enhance, VoiceFixer, HT-Demucs and single UVR weights, DPDFNet weights (check).
  Use the official card's licence; third-party "MIT" claims were wrong for MatAnyone 2 and MobileCLIP2.
- Retired or dying: Chatterbox, DeepFilterNet as a new dependency (02), Sora 2 API, Veo 3.1 preview ids, Imagen 4,
  OpenAI whisper-1 (reported).

**Islamic rules:**
- Never synthesise, clone, extend, re-time, re-voice or harshly process Quran recitation; no AI slow motion on it.
- Quran text only from Tanzil: never generated, never machine-translated, never drawn by a model.
- No ordinary or generated music (Lyria, ElevenLabs Music, Suno-type tools); AI-sung nasheeds only with the
  scholar's approval.
- Never generate prophets, Companions, angels, any depiction of Allah, the Hereafter, or real holy places. People
  and animals blocked by default; nature, patterns and architecture are safe.
- No scholar voice clone, lip sync, avatar, eye-contact change or "AI scholar". Clone only the owner's own voice.
- Never cut recitation to improve retention, even when analytics shows a drop there.

**Hardware (8 GB, 4 cores, Intel UHD 620):**
- No local video generation (2-56 minutes for a few poor seconds even on a 32 GB machine, 03).
- No GPU compositor: libplacebo / Vulkan measured 2-6x slower for colour, 2x for LUTs; D3D11VA decode 2x slower (05).
- No 16 GB-VRAM models, GIMM-VFI, SeedVR2 (can change faces), torch installers, pyannote.audio, free-threaded
  Python, Nuitka, an OFX host, GStreamer or a move to MLT. VVC export and AV1 uploads give no YouTube gain.

**Platform and policy:**
- No mass-produced look-alike Shorts or one-still recitation series (channel-wide demonetisation).
- No clipping of others' recordings without permission and added value.
- Never hide AI; do not write C2PA by default (it makes YouTube's label permanent).
- No Short over 60 s with uncleared audio; no keyword stuffing, rage hooks, virality scores or other apps' watermarks.
- No upload without approval; always send the privacy status.
- No CapCut draft automation, hosted video MCPs, cloud "Enhance Speech" by default, free-tier models or DeepSeek's
  API for private recordings; no Storyblocks / Envato / Artgrid automation; no n8n / Zapier inside Cutroom.
- MCP: no TCP port without an Origin check and a token; never trust a `.mcp.json` from a downloaded project; no
  Sampling or Roots (deprecated); no SDK v2 migration just to follow the spec.

---

## 6. Owner questions (merged, each with its default)

**Paid services and privacy**
1. Keys in DPAPI (question 28's default) or Windows Credential Manager (this brief)? *Default: Credential Manager
   for the new Connections page, moving DPAPI keys once.*
2. Monthly total $10, $15 or $20? *Default: about $15 (section 3).*
3. Prepaid services only? *Default: prepaid first; others with a warning.*
4. May a Paid-mode video send its audio to cloud transcription (X7 keeps it local)? *Default: X7 unchanged; a
   per-video choice, off, after a one-time comparison test.*
5. May Cutroom use 10 minutes from three of your Bayans (kept on your PC) as the Urdu test? *Default: ask first.*
6. Free Gemini key for public text, though Google may train on it? *Default: public text only.*
7. For documentaries, may Paid mode send the video itself to Gemini? *Default: no.*
8. Stop forcing "private" for YouTube? *Default: yes, with an explicit privacy choice and one approval.*

**Publishing and growth**
9. In the YouTube Partner Programme? *Default: if near the bar, apply before 31 January 2027.*
10. Extra YouTube permissions (`youtube.force-ssl`, `yt-analytics.readonly`)? *Default: ask at first use;
    analytics off until turned on.*
11. Auto-dubbing on recitation videos? *Default: Cutroom reminds you to set "Publish manually".*
12. Link each Short to the main video, one Short a day after it? *Default: yes, shown before the approval.*
13. Chapters automatic in Complete Edit, or by button? *Default: automatic, editable, in the talk's language.*
14. Title order; Hindi titles and captions? *Default: Urdu script + Roman Urdu keyword, English localization, Arabic
    for recitation videos; no Hindi until you say.*
15. Do you clip other scholars' Bayans, with permission? *Default: the originality guard warns, never blocks.*
16. Faces in thumbnails? *Default (proposed here; 06 gave none): offer both; no-face layouts first for recitation.*
17. WhatsApp Channels / Status? *Default: a WhatsApp preset only if yes.*
18. Upload 1080p at 1440p? *Default: a choice; 1080p stays default.*

**Captions, translation, Quran**
19. Caption translation into Phase C; which pairs? *Default: yes; Urdu -> English, sidecar SRT + optional two-line.*
20. Translation engine? *Default: follow the video's mode; IndicTrans2 offline after a test.*
21. A starting glossary you edit; "the Prophet ﷺ" or "Prophet Muhammad (peace be upon him)"? *Default: start the
    list; you choose.*
22. Partial verse recited: whole verse's Kanzul Iman line? *Default: whole verse.*
23. Words never emphasised, and colours? *Default: never Quran text or names of Allah; you choose colours.*
24. Recitations in Hafs 'an 'Asim? *Default: Hafs; others stay "uncertain".*
25. Attribution line for the NVIDIA model? *Default: yes, on the licences page.*

**Voice and generation**
26. AI voice; clone your own voice? *Default: scratch voice and your own clone only; never Quran; always marked.*
27. Generated people and animals? *Default: blocked.*
28. Real holy places, even stylised? *Default: never.*
29. Generated nature sound effects? **Reports differ:** 03 keep deferred; 07 allow if not musical. *Default: keep
    deferred, as you decided on 6 November.*
30. Generation providers? *Default: Google only first.*
31. Generation budget? *Default: the same budget, its own ledger line.*
32. Tick "altered or synthetic" for realistic generated shots? *Default: yes; you may untick abstract patterns.*
33. C2PA on export? *Default: no.*
34. Translated voice tracks of your own Bayans? *Default: deferred; captions first.*
35. Eye contact, dubbing, avatars? *Default: out.*

**Audio and picture**
36. Recitation reverb: keep or make dry? *Default: keep what the recording has; never change it automatically.*
37. "Reduce room echo" automatic or a button? *Default: a button plus a suggestion.*
38. Remove music from old clips, keep the voice? *Default: offered, unticked, listen first.*
39. Cut and loop nasheeds to fit? *Default: only at phrase ends.*
40. Fast hardware export as default? *Default: off for exports, on for previews.*
41. Phone HDR or Log footage? *Default: colour management stays P2; build the HDR LUT only.*
42. A graphics card besides the UHD 620? *Default: plan for CPU.*
43. VST3 plug-ins you own? *Default: hosting after voice cleaning.*
44. Record voice-overs in Cutroom? *Default: yes, P2.*
45. Old low-resolution Bayans to upscale? *Default: low priority.*

**Agents**
46. May an agent start heavy jobs? *Default: yes - Local AI, one job at a time, new files, never publishing.*
47. May "Connect Claude" write the Claude configuration? *Default: yes, on click, shown first.*
48. Claude Desktop or Claude Code? *Default: Claude Code only; no MCP Apps work now.*
49. Live session still P3? *Default: yes.*

---

## 7. Sources

Each report lists its links and dates (most read on 13 November 2026). Several say the shared search budget ran out
and mark what they could not check.

- `00-brief.md` - the brief all researchers followed.
- `01-ai-editing-products.md` - commercial editors 2025-2026 and the gap table.
- `02-open-source-models.md` - open models (speech, Quran, cleanup, masks, depth, vision, TTS) and open editors.
- `03-ai-generation.md` - generation prices and shutdowns, the Islamic generation table, provenance, the design.
- `04-agents-mcp-automation.md` - the MCP spec, editor MCPs, job tools, benchmarks, YouTube API, linking.
- `05-engine-audio-video.md` - measurements on this laptop, colour, formats, audio, packaging.
- `06-creators-publishing-linking.md` - monetisation rules, linking, SEO, captions, thumbnails, analytics.
- `07-paid-addons-10-20-usd.md` - Connections, Gemini, voice, transcription, translation, backup, bundles.
