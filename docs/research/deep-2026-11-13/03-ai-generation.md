# 03 - AI generation of video, images and sound inside Cutroom (research of 13 November 2026)

Topic: cloud and open models that generate video, images, voice and sound effects; generative editing (extend a shot,
fill to 9:16, remove objects, relight, lip sync, dubbing, avatars); the owner's Islamic rules; provenance (C2PA,
SynthID, platform labels); and how Cutroom should offer generation.

Read first: docs/DECISIONS.md (R15, Q14, X13, 27, X7, Q8, P02, P06), plan_v2_content.py (section 5.4 row "Sora 2, Kling,
Higgsfield, Wan, LTX-2" = REFERENCE; NEW_MODULES "Generate extension" 30-50 h P3 Step 19; "Remove Object / Clean
Plate" 26-40 h P2; "Parallax photos"; deferred rows "translation and dubbing", "generated sound effects"),
CAPABILITY_REGISTER rows t25.generative-service-tools (Pending / evaluate), deferred.translation-dubbing,
deferred.generated-sfx (owner decided 2026-11-06 not to build now), ai_budget.py (per-video USD ledger, estimate(),
Guard.before / after), content_policy.py (check_image() reserved for "generative extensions"), project.py line 2407
(render-and-replace helper), and the last 60 commits.

Note on method: the web-search budget for this session ran out near the end, so a few facts below are marked
"unverified". Official pages were preferred: the Gemini API pricing and deprecations pages and the Runway developer
pricing page were read directly on 13 November 2026.

---

## 0. The three things that changed most in 2026 (read this first)

1. **The big names are dying fast.** OpenAI shut the Sora 2 API on 24 September 2026 (the plan already notes this).
   Google shut the Veo 3.1 preview model ids on the Gemini API on **22 October 2026** and Imagen 4 on **17 August
   2026**. The replacements are `gemini-omni-1.2-flash` (video, generally available 5 November 2026) and
   `gemini-nano-banana-2.1` (images, 6 October 2026). Any code that hard-codes a model name will break within
   months. Cutroom must keep model ids and prices in one dated data table (as ai_budget.PRICES already does for
   language models) and show a plain message when a model is retired.
2. **Generation got cheap.** Gemini Omni 1.2 Flash costs about **$0.07 per second at 720p** and **$0.02 per second
   at 360p** (drafts). A 6-second B-roll shot at 720p is about $0.42; a 1K still from Nano Banana 2.1 is about
   **$0.034** (half that in batch). The owner's default budget of $1.00 per video (ai_budget.DEFAULT_BUDGET_USD)
   buys about 14 seconds of 720p video or about 30 images.
3. **The owner's laptop cannot generate video locally.** Even on an RTX 4060 8 GB laptop *with 32 GB of system RAM*,
   Wan 2.2 5B gave distorted 480x480 clips of 33 frames in 95-180 s, and FramePack took 56 minutes for 4.8 s. The
   owner has 8 GB of system RAM, and these tools push 11 GB or more of the model into system RAM. Local video
   generation is not practical; generation should be a **Paid-mode cloud feature only**.

The owner already uses a Gemini key (commit 98fe6c8 handles "the owner's Gemini 503"). The same key reaches Nano
Banana 2.1, Gemini Omni video and Gemini TTS, so the first generation features need no new account.

---

## 1. Top 10 recommendations (ranked by value to this owner divided by effort)

| Rank | Item | Gap in Cutroom | Licence | Hardware | Effort | Value |
|---|---|---|---|---|---|---|
| 1 | **Islamic generation gate**: blocked subjects in prompts (English / Urdu / Arabic), face, person and letter checks on every generated frame, generated sound stripped by default, ordinary music refused | content_policy.check_image() exists but only for nudity; nothing Islamic-specific for generation | Own code; uses models Cutroom already has (person masks, face detection), optional RapidOCR (Apache-2.0) | CPU | M (2-4 d) | Very high: needed before any generation |
| 2 | **Gemini adapter for generation** (Nano Banana 2.1 stills, Omni 1.2 video) with a dated price and model table, cost estimate and Guard.before/after from ai_budget | "Generate extension" is planned (P3, 30-50 h) but there is no code | Cloud API (Google terms) | Cloud, Paid mode only | M (3-5 d) | High: uses the key the owner already has |
| 3 | **Provenance record and publishing disclosure**: each generated file gets a sidecar record (provider, model, prompt, date, cost, SynthID expected); Publishing pre-ticks YouTube's "altered or synthetic", TikTok's AI label, Meta's AI info when a realistic generated shot is in the export | Asset Library keeps source / licence; Publishing (a710c34) has no AI-disclosure step | Own code | CPU | S (1 d) | High: platforms now auto-detect and penalise non-disclosure |
| 4 | **Generate B-roll as the last fallback** in the planned B-roll proposals: first the owner's library, then free stock (X12), then "Generate a 4-6 s nature / sky / pattern shot" for the anchor word | Semantic media index and B-roll proposals are planned (55 h, P2); no generation step | Cloud | Cloud | M (2-3 d after rank 2) | High for Bayans and documentaries |
| 5 | **Extend Shot** (picture only, 1-4 s) for B-roll that is too short for the narration or a transition | Nothing; time stretch / slow motion exists (f5f04d1) | Cloud (Omni video-to-video) | Cloud | M (2-3 d) | Medium-high |
| 6 | **Fill to 9:16** (generative outpaint of sky / ground / walls) with the original pixels composited back on top so the centre is never altered | Reframe and Find Shorts exist; fill is blur or crop | Cloud (Omni video-to-video; Alibaba wan2.1-vace-plus API) | Cloud | M (3 d) | Medium-high for Shorts made from landscape B-roll |
| 7 | **Draft first, final later**: 2-3 drafts at 360p ($0.02/s), the chosen one rendered at 720p / 1080p; jobs in the overnight queue | Job queue exists (24a7346) | Own code | - | S (1 d) | Medium: halves cost |
| 8 | **Nature sound effects** (wind, rain, water, birds, footsteps, page turns, soft whoosh) generated with a music filter; never on recitation | Deferred by owner (2026-11-06); "Sound effects placement" uses own library (P3) | Cloud: ElevenLabs SFX $0.12/min direct or $0.01/s via Runway | Cloud | S-M (1-2 d) | Medium; owner must re-open the deferred row |
| 9 | **One aggregator adapter** (Runway developer API, fal or Higgsfield) for Kling, Seedance, Aleph object removal / relight, Hailuo, GPT Image 2, Ideogram, ElevenLabs with one key | Nothing | Cloud | Cloud | M (3-4 d) | Medium: insurance against the next shutdown |
| 10 | **Read C2PA on import** (keep "this file was AI-made" with the asset) and optional C2PA write on export | Nothing | c2pa-python: Apache-2.0 / MIT, Python 3.10+, MP4 supported | CPU | M (2-4 d) | Low-medium now; rises with EU marking rules |

Not in the top 10 on purpose: local video generation, lip sync, talking avatars, music generation (see section 4),
and dubbing (owner deferred; see 2.9).

---

## 2. Detailed findings

### 2.1 Cloud video generation: who is alive and what it costs (13 November 2026)

Prices are **per second of output**. "Direct" means the maker's own API; "Runway" means Runway's developer API,
which resells many models at $0.01 per credit (official page read 13 Nov 2026).

| Model | Status | Price | Notes for Cutroom |
|---|---|---|---|
| **Gemini Omni 1.2 Flash** (`gemini-omni-1.2-flash`) | GA 5 Nov 2026, no shutdown date | Direct: about $0.07/s at 720p (output tokens $12 / 1M). Runway: 360p $0.02, 720p $0.07, 1080p $0.10, 4K $0.21, +$0.01 per reference image and per input second | 3-15 s clips, native audio, video-to-video editing and multi-turn edits; SynthID on every output. **Best first choice.** |
| Gemini Omni 1.1 Flash | Shuts 3 Dec 2026 (routes to 1.2) | - | Do not build on it |
| **Veo 3.1 / Fast / Lite** (Gemini API preview ids) | **Shut down 22 Oct 2026** | Was $0.05-0.60/s | Still sold through Vertex ("GA Veo models on Gemini Enterprise Agent Platform") and Runway: veo3.1 $0.40/s with audio, $0.20 without; veo3.1_fast $0.15 / $0.10 |
| Sora 2 / Sora 2 Pro | **API shut 24 Sep 2026** | - | Gone. The plan's note is correct |
| Kling 3.0 / O3 / Kling 4 | Alive | Runway: 3.0 standard $0.09 (no audio) / $0.13 (audio); 3.0 pro $0.12 / $0.17; 4K $0.43; Kling 4 720p $0.157 (promo $0.126 to 30 Nov), 1080p $0.235 | Strong motion; Kling direct uses units of $0.14 |
| Seedance 2 / 2.5 (ByteDance) | Alive | Runway: seedance2 480p $0.14, 720p $0.30, 1080p $0.40; mini 480p $0.07; 2.5 720p $0.30 + input. BytePlus direct: about $0.76 per 5 s at 720p | Good quality, pricier |
| Wan 3 / Wan 3 Prime (Alibaba) | Alive, **closed weights** | Runway: wan3 480p $0.05, 720p $0.10, 1080p $0.20 | Cheapest good 720p after Omni; Wan 2.5-3.0 are API-only |
| Hailuo 3 / H3 Max (MiniMax) | Alive | Runway: h3_max 480p $0.05, 768p $0.08; hailuo3 768p $0.10. Hailuo 2.3 direct: $0.28 per 6 s at 768p | Cheap |
| Runway Gen-4 Turbo / Gen-4.5 | Alive | $0.05/s and $0.12/s | Gen-4 Turbo is image-to-video only |
| **Runway Aleph 2.0** | Alive | $0.28/s (56-credit minimum) | Video-to-video editing: remove / add objects, relight, change the camera angle, restyle |
| Luma Ray 3.2 | Alive | Per-duration; reported about $0.30 per 5 s at 720p, $1.20 at 1080p (third-party, unverified) | HDR / EXR output; not needed for this owner |
| Pika | API by custom quote only (Aug 2026) | - | Skip |
| Higgsfield | Its own pay-per-use API (no subscription, $5 minimum top-up, 50+ models) | Prices change often | An aggregator, like Runway / fal |
| Grok Imagine 1.5 | Alive | Lite 480p $0.02/s | Low quality tier, cheap |

Why it matters for this owner: Bayans and documentaries need calm B-roll (skies, sea, desert, rain, light through
windows, patterns) far more than action scenes. The cheapest tiers are enough: Omni 720p, Wan 3 720p, Hailuo.

Sources:
- Gemini API pricing (read 13 Nov 2026): https://aistudio.google.com/docs/pricing
- Gemini API deprecations (read 13 Nov 2026): https://aistudio.google.com/docs/deprecations
- Runway developer pricing (read 13 Nov 2026): https://docs.dev.runwayml.com/guides/pricing/
- Sora shutdown coverage (2026): https://techjacksolutions.com/ai-brief/openai-videos-api-sora-2-deprecated-september-2026/ ,
  https://venturebeat.com/technology/openai-is-shutting-down-sora-its-powerful-ai-video-app
- Gemini Omni 1.2 price and length (third-party, Nov 2026): https://braindetox.kr/en/posts/gemini_omni_1_2_flash_video_api_price.html ,
  https://www.segmind.com/@abhilashmirji/gemini-omni-1-2-flash
- Wan closed weights after 2.2 (2026): https://howaiworks.ai/models/wan.md , https://www.orcarouter.ai/blog/wan-3-0-release-date
- Hailuo 2.3 price: https://www.developersdigest.tech/models/video-generation/minimax
- BytePlus Seedance: https://docs.byteplus.com/docs/ModelArk/1544106
- Higgsfield API (2026): https://higgsfield.ai/blog/higgsfield-api
- Luma Ray 3.2 (2026): https://docs.agents.lumalabs.ai/guides/pricing/

Confidence: high for Google and Runway (official pages read today); medium for the others.

### 2.2 Cloud image generation

| Model | Price per image | Notes |
|---|---|---|
| **Nano Banana 2.1** (`gemini-nano-banana-2.1`) | about $0.034 (1K), $0.050 (2K), $0.113 (4K); batch half: $0.017 (1K) | Google's recommended replacement for Imagen 4. Same Gemini key |
| Gemini 3.1 Flash Image | $0.045 (0.5K), $0.067 (1K), $0.101 (2K), $0.151 (4K) | |
| Gemini 3.1 Flash Lite Image | about $0.034 (1K); batch $0.017 | Cheapest Google option |
| Gemini 3 Pro Image | $0.134 (1K/2K), $0.24 (4K) | Best Google quality |
| Gemini 2.5 Flash Image (first "Nano Banana") | $0.039 | Shuts 15 Mar 2027 - do not build on it |
| **Imagen 4 / Ultra / Fast** | **Shut down 17 Aug 2026** | Gone from the Gemini API |
| OpenAI GPT Image 2 (released 21 Apr 2026) | Token-billed; about $0.006 / $0.053 / $0.211 at 1024x1024 low / medium / high | Claimed good at Arabic text (vendor claim) |
| Ideogram 3.0 / 4.x | 3.0: $0.03 / $0.06 / $0.09; via Runway Ideogram 4.0 $0.04-0.11 | One Aug 2026 guide says Ideogram 4 is unreliable for Arabic |
| FLUX.2 [klein] 4B (open, Apache-2.0) | Free locally | Needs about 8.4-13 GB VRAM: **not on this laptop**; the 9B is non-commercial |

Uses that fit the owner: Bayan backgrounds (sky, dawn, sea, desert, starry night), geometric / arabesque textures,
paper and ink textures, map textures for the planned animated documentary maps, thumbnail backgrounds, and stills
for the planned parallax photos (P3).

**A hard rule:** no generated image may carry words. Image models still invent wrong Arabic and Urdu letters; a
picture with a wrong letter in a Quran-like script would be a serious error. Cutroom already draws every text itself
from Tanzil (1075956). So prompts always add "no text, no letters, no calligraphy", and the gate (rank 1) checks the
result for letter-like marks (RapidOCR is already listed OPTIONAL in plan section 5.4) and refuses it, or asks.

Sources: Gemini pricing and deprecations pages above (13 Nov 2026); GPT Image 2 output examples (May 2026):
https://dev.to/tokenmixai/gpt-image-2-api-developer-guide-pricing-thinking-mode-and-production-integration-2026-28p5 ;
Ideogram rate card snapshot: https://usagepricing.com/blueprint/ideogram ; Arabic text claims (Aug 2026):
https://invideo.io/blog/best-ai-model-text-in-images/ ; FLUX.2 klein (2026): https://bfl.ai/blog/flux2-klein-towards-interactive-visual-intelligence ,
https://bfl.ai/models/flux-2-klein

### 2.3 Open video models: can any run on the owner's laptop?

| Model | Code / weights licence | Last push | Smallest hardware reported | Verdict |
|---|---|---|---|---|
| Wan 2.2 (TI2V-5B, A14B) | Apache-2.0 / Apache-2.0 | 21 Sep 2026, 18.6k stars | 5B FP8 fits 8 GB VRAM with offload, but needs plenty of system RAM; on RTX 4060 + 32 GB RAM: 480x480, 33 frames, 95-180 s, "distorted, barely any motion"; the 14B "Rapid" merge: 111 s, offloading 11 GB to RAM | Not on 8 GB RAM. Last open Wan; Wan 2.5-3 are closed |
| Wan 2.1 VACE (edit, extend, outpaint) | Apache-2.0 | 17 Oct 2025 | 1.3B / 14B; 14B native 81 frames at 720x1280 | The best open design for "extend" and "outpaint"; local use impossible here; Alibaba sells it as `wan2.1-vace-plus` (has 720x1280 = 9:16) |
| LTX-2 / LTX-2.3 (Lightricks; video **with sound**) | Code Apache-2.0; **weights: LTX-2 Community License** (free under about $10 M yearly revenue, not OSI open source) | 12 Nov 2026, 10.2k stars | 8 GB only with Q4 GGUF and "aggressive" settings; usually out of memory | Not on this laptop; licence OK for the owner but cannot be bundled as open source |
| HunyuanVideo 1.5 | Tencent Hunyuan Community licence (**excludes EU, UK, South Korea**) | Apr 2026 | about 14 GB VRAM with FP8 + offload | Skip (plan already lists this licence trap) |
| FramePack (on HunyuanVideo weights) | Code Apache-2.0; weights inherit the Hunyuan licence | Oct 2025, 17.4k stars | 6 GB VRAM; 2.5 s/frame on a 4090; RTX 4060 laptop + 32 GB RAM: **56 min for 4.8 s** | Too slow; Hunyuan licence |
| CogVideoX | Apache-2.0 code (weights: 2B Apache, 5B CogVideoX licence) | Nov 2025 | about 12 GB+ | Old, overtaken |
| Mochi 1 | Apache-2.0 | Oct 2026 | 20 GB+ realistically | Skip |
| SkyReels V2 | NOASSERTION (custom) | Jan 2026 | 14B: large GPU | Skip |
| WanGP (deepbeepmeep; the "GPU poor" launcher) | NOASSERTION (check terms) | 13 Nov 2026, 11.6k stars | "as low as 6 GB VRAM" for some models | A launcher, not a model; system RAM still the wall |

Conclusion: **REFERENCE only, exactly as the plan says.** On 8 GB of system RAM the offloading these tools depend on
has nowhere to go. If the owner later buys a PC with 32-64 GB RAM and a 16 GB GPU, Wan 2.2 5B / LTX-2.3 become a
"Local generation" option through ComfyUI as an external engine; nothing to build now.

Sources: RTX 4060 tests (Mar-May 2026): https://lilting.ch/en/articles/wan22-comfyui-rtx4060-i2v ,
https://lilting.ch/en/articles/local-long-video-fastwan-framepack-rocm ; FramePack README figures via
https://www.tomshardware.com/tech-industry/artificial-intelligence/framepack-can-generate-ai-videos-locally-with-just-6gb-of-vram ;
LTX-2 licence: https://huggingface.co/Lightricks/LTX-2.3/blob/main/LICENSE ; LTX on 8 GB: https://aistudynow.com/how-to-run-ltx-2-3-on-an-8gb-gpu-without-oom-errors/ ;
HunyuanVideo 1.5 VRAM and licence: https://insiderllm.com/guides/local-ai-video-generation/ ; VACE: https://github.com/ali-vilab/VACE ,
https://www.alibabacloud.com/help/en/model-studio/wanx-vace-api-reference ; repo licences and dates from the GitHub API, 13 Nov 2026.

### 2.4 Generative editing features, one by one

**a) Extend a shot ("generative extend").** Adobe Premiere has had it since April 2025 (25.2): up to 2 s of
picture or 10 s of sound alone, 4K and vertical, with Content Credentials on the generated frames. For Cutroom the
same idea is "Extend Shot" on the selected clip: send the last 1-2 s as input to Omni 1.2 video-to-video (about $0.07
per output second plus $0.01 per input second at 720p), receive 1-4 s more, cut the join where the frames match, and
place it as new media with render-and-replace (project.py 2407) in one undo.
- Safe uses: a sky, sea, desert, dome or minaret shot that ends before the sentence does; a hold for a title.
- **Picture only.** The extension's sound is thrown away; the clip's original sound or room tone is kept. On a
  recitation range the command is refused (protected ranges, X1 / R07): recitation must never be lengthened.
- Not on a person speaking: an extended speaker is a realistic made-up action of a real person.
Effort M. Confidence medium (Omni's extend behaviour is documented by resellers, not yet by Google's own page that I
could read). Sources: https://petapixel.com/2025/04/02/adobe-premiere-pro-update-adds-4k-generative-extend-new-search-panel-and-much-more ,
https://community.adobe.com/announcements-727/generative-extend-is-now-in-premiere-pro-1546584 (Jan 2026).

**b) Fill to 9:16 (outpainting).** Cutroom's Reframe and Find Shorts (ab5be05) already make vertical sequences by
cropping or a blurred background. Generative fill helps landscape B-roll where a crop loses the subject. Design:
generate a 9:16 canvas from the shot (Omni video-to-video, or Alibaba's wan2.1-vace-plus API with size 720x1280),
then **paste the original pixels back in the centre** so the real footage is untouched and only the added sky or
ground is generated. Refuse it on a speaker's clip (the face area must never be re-rendered) unless the owner
confirms. Effort M. Sources: https://www.alibabacloud.com/help/en/model-studio/wanx-vace-api-reference ,
https://docs.comfy.org/tutorials/video/wan/vace.md

**c) Remove an object / inpaint video.** Already planned as "Remove Object / Clean Plate" (P2: removelogo, clean
plate without a model, LaMa / MI-GAN for stills). Newer open video models do not change the plan:
- MiniMax-Remover (NeurIPS 2025): about 14 GB VRAM at 480p; **no licence file** in the repo - do not use.
- DiffuEraser: Apache-2.0 but heavy (SD-based), last push Apr 2025.
- ProPainter: non-commercial (already rejected).
A cloud path for Paid mode is new: Runway Aleph 2.0 ($0.28/s) or Omni video-to-video can remove a logo, a person in
the background or a sign. Offer it as a second button beside the local Clean Plate, with the cost shown.
Sources: https://arxiv.org/abs/2505.24873 ; GitHub API (licences) 13 Nov 2026; Runway pricing page.

**d) Relighting.** Aleph 2.0 relights video in the cloud; IC-Light (Apache-2.0 code, Feb 2025) relights stills on a
GPU. Low value for Bayans (the speaker's face is where relighting matters, and changing it is the risky part). Skip
for now; colour tools cover most needs.

**e) Lip sync for dubbing.** Open options: LatentSync 1.5 (Apache-2.0, 8 GB VRAM; 1.6 needs 18 GB), MuseTalk 1.5
(MIT, weights usable commercially, 4 GB VRAM: an 8 s video took about 5 min on an RTX 3050 Ti laptop; its
dependencies such as S3FD, dwpose and face-parsing carry their own licences), video-retalking (Apache-2.0, old),
InfiniteTalk (Apache-2.0, Wan-14B based, heavy). Cloud: Runway Act-Two $0.05/s; ElevenLabs Dubbing v2 $2.20/min.
**Recommendation: do not build.** Lip sync re-draws the mouth of a real scholar so he appears to say words in a
language he did not speak. YouTube counts "making a real person appear to say something they didn't" as content
that must be disclosed, and for religious speech the risk of a wrong word put in a scholar's mouth is too high.
Sources: https://github.com/bytedance/LatentSync , https://github.com/TMElyralab/MuseTalk (read 13 Nov 2026),
https://news.creeta.com/en/open-source-lip-sync-models-2026/

**f) Talking avatars** (HeyGen, Runway GWM-1 avatars at $0.01 per 3 s, InfiniteTalk): **avoid** for this owner -
a generated human face speaking religious content combines every risk in section 2.6.

### 2.5 Voice, dubbing and sound effects

**Text to speech and voice.**
- ElevenLabs API (official page, 13 Nov 2026): v4 / v3 / Multilingual v2 $0.08 per 1 000 characters, Flash / Turbo
  and v4 Turbo $0.04; Voice Changer $0.12/min; Dubbing v1 $0.33/min with watermark, $0.50 without; Dubbing v2
  $2.20/min. Eleven v3 lists Arabic, and the v3 launch post (June 2025) lists Urdu; ElevenLabs now says v4 is the
  latest model (its language list not checked - unverified).
- Gemini TTS (same key as now): `gemini-3.8-flash-tts` costs about $0.00225 per 10 s of audio until 31 Dec 2026 and
  doubles from 1 Jan 2027; the older preview TTS ids shut 17 Nov 2026. Urdu support not confirmed (unverified).
- Open: Chatterbox (MIT, 23 languages including Arabic, **no Urdu**, and **retired in August 2026**); SILMA TTS
  (Arabic / English, MIT code, Apache-2.0 weights, cloning from 8 s); Piper (already SKIP in the plan: GPL engine,
  no cloning, but has Urdu voices).
Where it fits: a narration voice for a documentary written by the owner, or the owner's *own* cloned voice for a
pickup line he forgot to record (YouTube: "cloning one's own voice to create voice overs or dubs" needs no
disclosure). Never for a Qari, never for a Quran verse, never for another scholar's voice.

**Dubbing pipelines** (ideas only; the owner deferred "translation and dubbing"): pyVideoTrans (GPL-3.0, 19.7k stars,
pushed 13 Nov 2026) and VideoLingo (Apache-2.0, 19.2k stars) do transcribe, translate, speak and fit to the timing,
without lip sync. YouTube now lets creators upload their own language tracks and offers auto-dubbing (27 languages,
Feb 2026; Urdu not confirmed). For this owner the safe order is: (1) translated captions with a glossary (planned
P3), (2) an optional separate audio track in another language read by a voice, uploaded as a YouTube
multi-language track, labelled as a translation, with the recitation kept in the original Arabic and its Kanzul Iman
line in captions, (3) never lip sync.
Sources: https://elevenlabs.io/pricing/api (13 Nov 2026); https://elevenlabs.io/docs/help-center/other/what-languages-do-you-support ;
https://github.com/resemble-ai/chatterbox (13 Nov 2026); https://huggingface.co/maanka2/silma-tts ;
https://videodubbing.com/blog/post/youtube-multi-language-audio-tracks-setup-guide-2026/

**Sound effects.**
- ElevenLabs SFX: $0.12 per minute direct; via Runway $0.01 per second or $0.02 flat.
- ByteDance seed_audio via Runway: $0.0025 per second.
- Stable Audio Open Small (341 M, runs on a phone CPU, 11 s in under 8 s on Arm): weights under the Stability AI
  Community License (free under about $1 M yearly revenue per most sources; not open source); the code
  (stable-audio-tools) is MIT. A CPU-local SFX option is realistic here, but the licence is not GPL-style, so it must
  stay an optional download, never bundled.
- MMAudio (sound from the video's pictures, very good Foley): code MIT, **weights CC-BY-NC 4.0 (non-commercial)** -
  avoid if the channel earns money.
- Music generators (Lyria 3.5 at $0.08 per song, ElevenLabs Music $0.15/min, Seed audio music): **refuse in Islamic
  videos** (R15, Q14, X13). Al-Azhar's Observatory has also condemned AI-made "Quranic songs" (Jan 2026 reports).
Islamic rule for SFX: sounds of nature and objects only; the prompt filter refuses words like music, beat, drum,
melody, piano, guitar, synth (and the Urdu / Arabic equivalents), and the result is checked by Cutroom's own speech
map, which already tells held music from speech (38a76ca), before it is placed. Never under protected recitation
(the existing nasheed rule already mutes beds there).
Sources: https://stability.ai/news/stability-ai-and-arm-release-stable-audio-open-small-enabling-real-world-deployment-for-on-device-audio-control (May 2025);
https://huggingface.co/stabilityai/stable-audio-open-small ; https://github.com/hkchengrex/MMAudio (read 13 Nov 2026);
https://www.dar-alifta.org/ar/fatwa/details/22369/ ; Al-Azhar statement summarised via
https://akhbarelyom.com/news/newdetails/4866111/1/

### 2.6 The owner's Islamic rules applied to generation

Scholars disagree on AI pictures of living beings: Islamweb (2024-25) treats AI images of people as outside the
forbidden image-making; Darul Iftaa Birmingham and Hanafi Q&A sites treat them like any picture of a living being
(forbidden); Jordan's Dar al-Ifta (July 2025) says it depends on use; Malaysia's mufti forbids depicting real
people without need. All agree that **trees, landscapes and other non-living things are permitted**. Egypt's Dar
al-Ifta (Dec 2025 - Jan 2026) forbade using AI to depict the Divine and issued a fatwa about AI videos of the Day of
Judgement; Al-Azhar's senior scholars (Feb 2025) forbade watching a drama that portrays the Companions. Because the
owner follows the Kanzul Iman tradition, the default should be the stricter view, with the owner's own scholar
asked (open question 1).

| Use | Verdict | Why |
|---|---|---|
| Skies, clouds, sunrise, stars, rain, sea, rivers, desert, mountains, trees, flowers | **Safe** | Non-living; agreed permitted |
| Abstract light, bokeh, smoke, ink in water, paper and parchment textures | **Safe** | |
| Geometric / arabesque patterns, tile and wood textures, calligraphy-*like* backgrounds with **no real letters** | **Safe with the letter check** | Wrong letters could look like Quran text |
| Map terrain textures for the animated maps (Cutroom draws the labels itself) | **Safe** | |
| Extending a nature or architecture shot by 1-4 s; filling sky / ground for 9:16 with original pixels kept | **Safe** | Production help; YouTube's "extending a backdrop" example needs no label |
| Removing a logo, a sign or a passer-by from the background | **Safe** | Production help; render-and-replace keeps an undo |
| Nature sound effects (wind, rain, water, birds, footsteps, pages) | **Safe with the music filter** | No instruments |
| Generic, clearly unreal mosque-like architecture | **Caution** | Not a real place, but viewers may think it is; label it |
| Real sacred places (Kaaba, Masjid an-Nabawi, Al-Aqsa, Ka'bah interior, Rawdah) | **Avoid; use real licensed footage (X12)** | A made-up "real" holy place misleads; YouTube requires disclosure of "AI generated extra footage of a real place" |
| Animals | **Caution / blocked by default** | Scholars differ (living beings) |
| People, faces, crowds, hands, silhouettes of people | **Blocked by default** | Scholars differ; also deepfake rules |
| Prophets, Companions, angels, any depiction of Allah, Jannah / Jahannam, the Day of Judgement | **Never** | Forbidden by consensus / Dar al-Ifta fatwas |
| Quran text, verse captions, Arabic or Urdu words in a generated image | **Never** | Text only from Tanzil (X3) |
| Recitation audio: extending, re-voicing, cloning a Qari, denoising by a generative model that re-synthesises | **Never** | "Recitation never altered" (R07, X1) |
| Ordinary or generated music; AI "nasheeds" sung by a model | **Never** (AI nasheed: ask) | R15, Q14, X13 |
| Lip sync or talking avatars of scholars | **Never** | Puts words in a real person's mouth |

Enforcement (rank 1): a local word list (English, Urdu, Arabic, Roman Urdu) refuses blocked subjects **before any
money is spent**; every prompt gets "no people, no animals, no text" added for Islamic videos; on return, sampled
frames are checked with Cutroom's existing person masks / face detection and the existing open_nsfw
(content_policy.check_image), plus a letter check; a failure means the file is not placed (the owner may look and
override only for the "Caution" rows, and the override is logged like the content policy's "confirmed" verdict).

Sources: https://islamweb.net/en/fatwa/528754/ruling-on-ai-generated-images-using-music-and-earning-from-youtube ;
https://daruliftabirmingham.co.uk/home/?p=35993 ; https://dar-alifta.org/en/fatwa/details/24168/creating-an-ai-generated-video-of-a-deceased-person ;
https://www.dar-alifta.org/ar/Fatwa/Details/22537/ (Day of Judgement, 30 Dec 2025);
https://www.masrawy.com/Islameyat/others-islamic_ppl_news/details/2026/1/6/2920778/ (6 Jan 2026);
https://www.newarab.com/news/al-azhar-bans-viewing-inappropriate-ramadan-series-muawiya (Feb 2025).
Confidence: high that nature is safe; the rest is a matter for the owner's scholar.

### 2.7 Provenance: C2PA, SynthID and platform labels in 2026

- **YouTube** (help page read 13 Nov 2026; automatic detection added May 2026): must disclose realistic content
  that shows a real person doing or saying what they did not, alters footage of a real event or place, or
  "generates a realistic scene that didn't actually occur" - examples include "AI generated extra footage of a real
  place" and "AI generated music". No disclosure needed for unrealistic content, colour and lighting changes,
  background blur, captions, upscaling and audio repair, cloning one's own voice for voice-overs or dubs, and "AI
  generating or extending a backdrop to simulate a moving car". YouTube labels automatically when it detects AI or
  finds **C2PA** metadata, and then the creator **cannot remove the label**. Disclosure alone does not cut reach or
  monetisation; repeated non-disclosure can mean removal or suspension from the Partner Programme. The label sits
  under the player for photorealistic long-form videos.
- **TikTok** (newsroom, Mar and Jul 2026): labels content with C2PA Content Credentials, adds invisible watermarks to
  AI content and to C2PA uploads, auto-detects, and has labelled over 3 billion items; TikTok joined the C2PA
  steering committee (Jul 2026). Creator labelling is still required for realistic AI content.
- **Meta**: "AI info" label, read from C2PA and IPTC metadata and self-disclosure; for content only *edited* with
  AI the label sits in the post menu. No confirmed 2026 change (sources conflict).
- **SynthID**: Google puts SynthID in every Omni / Nano Banana output (no switch to turn it off). The public SynthID
  Detector opened on 7 Oct 2026 for images, video and audio from Google and partners (OpenAI, NVIDIA, ElevenLabs
  reported). So Google-made B-roll in an export will be detectable even after Cutroom re-encodes it - one more reason
  to disclose honestly.
- **EU AI Act Article 50**: transparency duties apply from 2 Aug 2026; the machine-readable marking duty for systems
  already on the market reportedly moved to 2 Dec 2026; a voluntary Code of Practice (final June 2026) exists. The
  duty to mark falls mostly on the *generator* providers (Google etc.); a deployer must disclose deepfakes. Cutroom
  is not the generator, but as a GPL tool it should make honest disclosure easy.
- **C2PA tooling**: c2pa-python (Apache-2.0 / MIT, Python 3.10+, MP4 supported, pushed 12 Nov 2026); c2patool does
  not support fragmented MP4. A manifest written by Cutroom needs a signing certificate; a self-made one shows as
  "unknown signer". Writing C2PA also makes YouTube label the video permanently, so it must be the owner's choice,
  not a default.

Recommendation (rank 3): every generated file gets a provenance record (the Asset Library's source / author / licence
fields plus provider, model id, prompt, date, cost, "SynthID expected: yes"); an export keeps a list of the
generated ranges it contains; Publishing then pre-ticks "Altered or synthetic content" on YouTube and the AI label on
TikTok / Meta **only when a realistic generated range is in the export**, shows which shots, and lets the owner
untick for unrealistic ones (patterns, abstract light). Rank 10 (C2PA read / write) comes later.

Sources: https://support.google.com/youtube/answer/14328491 (read 13 Nov 2026);
https://www.techwyse.com/news/platform-updates/youtube-automatic-ai-labels-disclosure-may-2026 ;
https://newsroom.tiktok.com/tiktok-ssa-shares-more-ways-to-spot-shape-and-understand-ai-generated-content?lang=en-ZA (Mar 2026);
https://c2pa.org/c2pa-welcomes-tiktok-to-steering-committee/ (Jul 2026);
https://techcrunch.com/2024/07/01/meta-changes-its-label-from-made-with-ai-to-ai-info-to-indicate-use-of-ai-in-photos ;
https://petapixel.com/2026/10/08/googles-synthid-ai-detector-is-now-freely-available-to-everyone/ ;
https://www.faegredrinker.com/en/insights/publications/2026/7/eu-ai-act-commission-confirms-transparency-code-of-practice-as-adequate-and-publishes-final-version-of-its-guidelines-on-transparency-obligations ;
https://www.addleshawgoddard.com/en/insights/insights-briefings/2026/technology/eu-ai-act-code-practice-marking-labelling-ai-generated-content/ ;
https://github.com/contentauth/c2pa-python

### 2.8 How Cutroom should offer generation (the design)

This fills the planned "Generate extension" row (30-50 h, P3, Step 19) and fits decisions X7, Q8, P02, P17 and the
"AI edits apply directly with one undo" decision of 12 Nov.

1. **Where it appears.** Not a separate "AI studio". Five commands where the need arises:
   - B-roll proposals: "Generate a shot for this word" (only after the owner's library and free stock found nothing);
   - Timeline clip menu: "Extend Shot...", "Fill to 9:16...", "Remove Object (cloud)...";
   - Asset Library: "Generate Image..." (backgrounds, textures, thumbnails);
   - Sound panel: "Generate Nature Sound..." (if the owner re-opens the deferred row).
   - MCP: generate.* commands exist but are **owner-approval commands** (they spend money), like the owner-only
     commands of d4e3eb7.
2. **Mode.** Local: the commands show "Generation needs a paid AI; this video is Local" with a link to change the
   mode - no silent switch (P02, R18). Mixed and Paid: allowed. A separate "generation budget" line inside the
   video's budget (open question 4).
3. **Before anything is sent:** the Islamic gate (prompt check), then the estimate: seconds x price per second for
   the chosen resolution (+ input seconds + reference images), shown as "likely $0.42, at most $0.84 if one retry",
   using the same Guard.before() so the budget can never be passed silently.
4. **Draft first:** 2-3 drafts at 360p ($0.02/s on Omni) shown side by side; "Use this one" renders it at 720p or
   1080p. This also gives the owner a choice, which matters for taste.
5. **Run as a job** in the overnight queue (pause / resume / retry), with cancel.
6. **On return:** content_policy.check_image on sampled frames, the face / person / letter checks, generated sound
   stripped unless asked (Omni and Veo add their own sound, which can include music); duration and frame rate
   conformed with FFmpeg.
7. **Place it:** a new media file in the project folder with its provenance sidecar; inserted or render-and-replaced
   in **one undo**, with the recovery checkpoint; the Changes overlay (76bab06) shows "Generated: sky at dusk,
   Gemini Omni 1.2, $0.42".
8. **Publish:** the disclosure helper of 2.7.
9. **Maintenance:** one dated table of models and prices (like PRICES_CHECKED); a weekly check of the provider's
   model list; a retired model gives one plain sentence and offers the replacement.

### 2.9 Dubbing and translation (owner-deferred, noted only)
Best safe form when the owner wants it: translated captions first (planned P3 "Caption translation", Quran verses
never machine-translated), then an optional translated voice track of the owner's *own* Bayans (his own cloned voice
needs no YouTube disclosure; another speaker's voice needs that speaker's permission), uploaded as a YouTube
multi-language audio track. Cost check: a 30-minute Bayan through ElevenLabs Dubbing v1 is about $10-15; through
text-to-speech of a translated transcript (about 25 000 characters) about $2 at $0.08 / 1 000 characters, or under
$0.50 with Gemini 3.8 Flash TTS (Urdu / target-language quality unverified). Effort L. Keep deferred.

---

## 3. Where Cutroom is already ahead or on par

- **Budget and approval**: a per-video USD ledger with an estimate before every paid request and a stop before the
  budget (76a17d4, ai_budget.py) - most editors with generation (CapCut, Premiere credits) only show credits after
  the fact. Generation can reuse it directly.
- **Render-and-replace with one undo** is already the pattern for stabilise, reverse and time stretch; Premiere's
  Generative Extend works the same way.
- **Content policy** with a local classifier and a slot already reserved for generated pictures
  (content_policy.check_image).
- **Islamic audio rules** in code: no ordinary music in Islamic videos (e0d1db0, f634e89), nasheeds muted under
  recitation (8f51d1c), protected recitation (X1) - stronger than any commercial editor.
- **Text never generated by a model**: verse captions from Tanzil (1075956), so the main danger of image models
  (wrong Arabic letters) is already avoided for captions.
- **Provenance habit**: the Asset Library already records source, author, licence and URL, and derived copies
  inherit them.
- **The plan's judgement was right**: generated video is cloud-only "REFERENCE" for this laptop, and Sora's
  shutdown is already recorded.

## 4. Things to avoid, and why

- **Local video generation on this laptop** (Wan, LTX, Hunyuan, FramePack, CogVideoX, Mochi, SkyReels): 8 GB of
  system RAM; even 32 GB machines with 8 GB GPUs take 2-56 minutes per few seconds with poor quality.
- **Building on retired or dying ids**: Sora 2 (gone 24 Sep 2026), Veo 3.1 preview ids (gone 22 Oct 2026),
  Imagen 4 (gone 17 Aug 2026), Omni 1.1 (3 Dec 2026), gemini-2.5-flash-image (15 Mar 2027), old Gemini TTS preview
  ids (17 Nov 2026).
- **Licence traps**: HunyuanVideo / FramePack weights (EU / UK / South Korea excluded); MMAudio weights (CC-BY-NC);
  ProPainter (non-commercial); MiniMax-Remover (no licence); FLUX.2 klein 9B (non-commercial; the 4B is
  Apache-2.0); LTX-2 weights and Stable Audio Open (community licences with revenue caps - optional downloads only,
  never bundled); WanGP and SkyReels (custom licences); Chatterbox (retired Aug 2026, no Urdu).
- **"No content filter" wrapper studios** (for example Open-Generative-AI, already flagged in REPOSITORIES.md):
  wrong for this owner.
- **Music generation** (Lyria, ElevenLabs Music, Suno-type tools) in Islamic videos, and AI-sung "nasheeds" until
  the owner's scholar approves.
- **Lip sync, face swap, talking avatars, voice cloning of anyone but the owner**: misrepresents real people;
  religious words could be put in a scholar's mouth.
- **Generating real holy places, prophets, Companions, angels, the Divine, the Hereafter, or any Quran text.**
- **Writing C2PA by default**: it permanently labels the whole video on YouTube; make it a choice.
- **Hype**: many 2026 "price guide" sites are AI-written and disagree (for example Veo at $0.75/s); only the
  providers' own pages should feed Cutroom's price table.

## 5. Open questions for the owner (each with a default)

1. **Pictures of people and animals made by AI**: what does your scholar say? *Default: blocked; nature, patterns
   and architecture only.*
2. **Generated sound effects** were deferred on 6 Nov. May Cutroom generate *nature* sounds only (wind, rain,
   water, birds, pages), never music? *Default: keep deferred; use your own sound library.*
3. **Which providers?** Google only (your existing Gemini key: Omni video, Nano Banana images), or also one
   aggregator key (Runway / fal / Higgsfield) for Kling, Seedance, Aleph object removal and ElevenLabs? *Default:
   Google only first.*
4. **Budget for generation**: part of the existing per-video budget ($1.00 default = about 14 s of 720p video), or a
   separate line? *Default: same budget, with generation shown as its own line in the ledger.*
5. **Disclosure**: when a realistic generated shot is in a video, should Publishing always tick YouTube's
   "altered or synthetic content"? *Default: yes, ticked, with the list of shots; you may untick for abstract
   patterns.*
6. **Real holy places**: never generate them, even stylised? *Default: never; use real licensed footage (X12).*
7. **C2PA Content Credentials on export**: wanted later? It needs a signing certificate and makes YouTube's label
   permanent. *Default: no.*
8. **Translated voice tracks** of your own Bayans (no lip sync) for YouTube's multi-language audio: interested once
   Phase C is done? *Default: keep deferred; translated captions first.*
