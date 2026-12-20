# Paid add-ons for about $10-20 a month - what gives the most value, and how to connect it

Research for Cutroom Local, 13 November 2026 (topic 7 of the deep research; the owner's second request).

The owner's request, translated: "Also research what additional things we can incorporate into the tool for roughly
$10-20 per month that are most relevant and give us the maximum value for money. Integrate them so that, if the user
wants, they connect it and activate the paid part; otherwise everything works free."

How to read the prices: they were read on 13 November 2026 from the providers' own pages where possible (Google AI
Studio pricing, ElevenLabs API pricing and plans, ElevenLabs language list). Where only third-party pages were
available, the text says "reported" and gives the date. Several Gemini prices go up on 1 December 2026 or
1 January 2027 - this is marked. Prices change often; Cutroom's dated price table (ai_budget.PRICES_CHECKED) is the
right pattern and should be extended to every new service.

---

## What Cutroom already has (so nothing here is re-proposed)

- **Paid AI with the user's own key:** Claude, Gemini, OpenAI and any OpenAI-compatible endpoint
  (ai_providers.py), with "Test API Key" (commit 9ca2fe7), consent before text or frames leave the PC, keys
  DPAPI-encrypted in `<data>/ai/keys.json`.
- **Local / Paid / Mixed per video with a USD budget** (ai_budget.py, decisions X7, R18, P01, P02, Q8): an estimate
  before every paid request, a stop before the budget is passed, the ledger outside the project file.
- **Asset Hub extension:** Pexels, Pixabay, Unsplash, Openverse and more, with a licence table; Gemini image
  generation through the user's key, and a local placeholder card when no key allows pictures; a free-tier notice
  ("free Gemini keys may be used by Google to improve its products").
- **Publishing extension:** YouTube upload through the free YouTube Data API (OAuth with PKCE), tokens kept with
  DPAPI (open question 28 asks DPAPI or Credential Manager; default DPAPI).
- **Local speech and sound:** Whisper through FFmpeg, the forced aligner (0ca3b18), RNNoise voice denoise,
  de-esser (908e24b), loudness to target (79e5ebe), Quran verse captions from Tanzil (1075956).
- **Deferred on purpose:** caption translation, translation and dubbing (`deferred.translation-dubbing`), the cloud
  "Generate" extension for generated video (plan v2 section 5.3, P3).

**Real gaps that money could fill:** there is **no text-to-speech at all** in Cutroom (no voice-over, no scratch
narration); transcription is local only (slow on a 4-core laptop, weak for Urdu with Whisper); Auto Edit "sees" a
video only through at most 8 still frames; no generated B-roll; no cloud backup; no single place that lists every
paid connection with its balance.

---

## 1. Top 10 recommendations (ranked by value to this owner divided by effort)

| Rank | Item | Gap in Cutroom | Licence / terms | Hardware | Effort | Value |
|---|---|---|---|---|---|---|
| 1 | **"Connections" page**: one list of every paid service, a key or sign-in, Test, live balance, what leaves the PC, which features it switches on, a "$" mark on every paid command | Keys are spread over Model Settings, Asset Hub and Publishing; no balance shown | Cutroom's own code (GPL) | none | M (3-4 days) | Very high: every item below needs it |
| 2 | **One Gemini paid key, prepaid $10**: plans, whole-video watching (video and sound together, not 8 frames), thumbnails, cheap narration voice, translation - all from one key | Gemini is connected for text and frames only | Google's API terms allow use with the user's own key; paid-tier data is not used for training | cloud | M | Very high: the most features per dollar |
| 3 | **Narration and scratch voice (TTS)**: Gemini 3.8 Flash TTS as the cheap voice, ElevenLabs v3 as the premium Urdu / Arabic voice, Azure Speech free tier (500 000 characters a month free, Urdu voices) | No TTS at all | Commercial use allowed on paid plans; ElevenLabs Free plan is not for commercial use | cloud | M | High for documentaries and Shorts |
| 4 | **Cloud transcription as an option**: Groq Whisper turbo ($0.04 an hour, about 200x real time), Deepgram Nova-3 Urdu / Arabic ($200 free credit), ElevenLabs Scribe or Soniox for hard audio; the text then goes through Cutroom's own forced aligner | Local Whisper only: slow, weak Urdu | Pay per use with the user's key | cloud | M | High - but decision X7 keeps transcription local; owner must decide |
| 5 | **Caption translation with an LLM and a glossary** (Urdu / English / Arabic), using the key already connected; Quran lines always from Tanzil translations, never machine-translated | Deferred row | Uses existing keys | cloud or local | M | High for reach (English subtitles on Urdu Bayans) |
| 6 | **Thumbnails and still pictures in the main app** with Nano Banana 2 / 2 Lite (from $0.034 a picture) through the same Gemini key | Only in the Asset Hub extension | Google terms; output carries SynthID | cloud | S-M | Medium-high (every video needs a thumbnail) |
| 7 | **OpenRouter preset**: one key for many models (DeepSeek, Qwen, Mistral, Llama, Claude, Gemini), free models with a daily limit | The OpenAI-compatible provider can already reach it, but there is no preset or price list | OpenRouter terms; 5.5% fee on credit purchases (reported Oct 2026) | cloud | S (1 day) | Medium |
| 8 | **Cloud backup of projects (and optionally media)** to Backblaze B2 or Cloudflare R2 through the S3 protocol (10 GB free each; B2 about $6.95 a TB a month) | None | Pay per use | cloud | M | Medium (protects years of work for about $1 a month) |
| 9 | **Generated B-roll extension** (the planned P3 "Generate"): fal.ai (Kling, Wan, Veo), Runway Gen-4 Turbo, or Veo 3.1 Fast through the Gemini key; prepaid credit | Planned P3 | Pay per use; check each model's commercial terms | cloud | M-L (4-7 days) | Medium for documentaries; needs strict Islamic rules |
| 10 | **ElevenLabs Voice Isolator for a few bad recordings** ($0.12 a minute) and **Modal's free $30 a month of GPU** for heavy jobs later | RNNoise exists locally | Pay per use | cloud | S / L | Low-medium (local cleanup is already good) |

**The recommended monthly bundle (about $15, all prepaid, so it can never overspend):**

| Part | Monthly cost | What the owner gets |
|---|---|---|
| Gemini API prepaid credit | $10 | About 40 Auto Edit plans of one-hour Bayans + 10 whole-video "watch" passes + 30 thumbnails + 2 hours of narration voice + titles, descriptions and translations (worked example in section 2.2) |
| ElevenLabs pay-as-you-go (or Starter $6) | $5 | About 60-70 minutes of premium Urdu / Arabic / English narration (v3 / v4 at $0.08 per 1 000 characters) |
| Transcription | $0-2 | Deepgram's $200 sign-up credit covers hundreds of hours; after that Groq at $0.04 an hour |
| Backup | about $1 | 100-150 GB on Backblaze B2 |
| **Total** | **about $16** | |

A $10 version: Gemini alone (it covers plans, video, thumbnails, voice and translation). A $20 version: add $5 of
generated B-roll credit (fal.ai or Runway) for documentaries.

---

## 2. Detailed findings

### 2.1 Infrastructure first: the Connections page (rank 1)

**What it is.** One settings page (Settings > Connections, also reachable from Auto Edit > Model Settings and the
extensions) listing every service Cutroom can use, grouped by what it does: "AI brain", "Speech to text",
"Voice", "Pictures and video", "Translation", "Backup", "Publishing".

Each row shows:
- the service name and a one-line "what this switches on" (for example "Voice: narration lines, scratch voice for
  Shorts");
- **Free / Free credit / Paid** badge, and the price in plain words with the date it was checked ("$0.04 an hour of
  audio, checked 13 Nov 2026");
- a **Connect** button: paste a key (a link opens the provider's key page) or sign in (OAuth, like YouTube today);
- a **Test** button: one free or near-free call (list of models, account balance) with every failure in plain words
  (reuse the 9ca2fe7 pattern);
- the **balance** where the provider reports one (ElevenLabs subscription and character count, Deepgram project
  balance, Runway organisation credits, OpenRouter credits; Gemini shows the AI Studio spend page link because the
  API does not report a balance);
- **What leaves this PC** for that service (text only / audio / frames / the whole video / prompts) - the same
  one-time consent model as ai_providers (WHAT_LEAVES_FRAMES), extended to "audio" and "video";
- **Disconnect** (removes the secret from the store).

**Money rules (fit decisions Q8, P01, P02, X7):**
- Extend ai_budget's `Price` table with **unit prices**, not only tokens: per audio hour (transcription), per 1 000
  characters (voice, translation), per picture, per video second, per minute (voice isolator). A dated row per
  service, and `later` price changes (Gemini 3.8 Flash doubles on 1 January 2027 - the table already supports this).
- Every paid action goes through the same `Guard.before()` / `Guard.after()` with the video's ledger. Unit-priced
  work is easy to estimate exactly before it runs (the characters of the narration are known, the length of the
  audio is known, the number of pictures is known), so the worst case is accurate.
- Every paid command in menus and in the MCP catalogue carries a "$" mark and a tooltip with the estimate ("about
  $0.05 for this narration line"). With no key connected the command shows its free path instead, never an error.
- **Recommend prepaid accounts** where the provider offers them (Gemini prepay, Runway, fal.ai, OpenRouter,
  Deepgram credit): a prepaid balance is a hard limit the owner controls outside Cutroom, which fits P02 ("never
  overspend silently"). Gemini also has per-project monthly spend caps in AI Studio since March 2026.
- **Results are cached by content hash** (a narration line, a transcript, a picture prompt), so the owner never pays
  twice for the same thing after an undo or a crash. Every generated file gets a provenance record (service, model,
  voice, date, plan, licence) like the Asset Hub's PROVENANCE_KEYS.

**Keys and secrets.**
- Cutroom already keeps keys DPAPI-encrypted for the Windows user; open question 28 asks DPAPI or Windows Credential
  Manager (default DPAPI). Either is fine. If the owner says "Credential Manager": each secret is a generic
  credential named `Cutroom/<service>/<account>`; note that one credential holds at most 2 560 bytes
  (CRED_MAX_CREDENTIAL_BLOB_SIZE), enough for API keys and most OAuth refresh tokens, but long JSON token records
  should store only the refresh token. Credential Manager has one advantage: the owner can see and delete Cutroom's
  secrets in Windows' own Control Panel.
- Keys never go into project files, `.cutroomstyle` packages, the job journal, logs, MCP answers or crash reports.
  Add the known key shapes to the crash-report sanitizer (af347dd): `sk-ant-`, `sk-`, `sk-or-v1-`, `AIza`, `gsk_`,
  `r8_`, ElevenLabs and Deepgram 32-40 character hex keys, fal's `id:secret` form. A test should save a project and
  a crash ZIP with every service connected and fail if any stored secret appears in them.
- The MCP server must not expose keys and must not start paid work unless the video's mode is Paid or Mixed and the
  budget allows it (same Guard).

**Effort:** M (3-4 days): the page, a service registry (one table: id, title, group, key help URL, test call,
balance call, unit prices, what leaves the PC, which features it unlocks), the unit-price ledger, the sanitizer
patterns and tests. Confidence: high.

### 2.2 Gemini as the "one key" (rank 2)

**What it is.** Google's Gemini API, already a Cutroom provider for text and frames. The same key also does: native
**video understanding** (pictures and sound together), audio understanding, **text-to-speech**, **image
generation** (Nano Banana), **video generation** (Veo / Gemini Omni), embeddings and Google Search grounding.

**Prices (Google AI Studio pricing page, read 13 November 2026, Standard paid tier, per million tokens):**

| Model | Input | Output | Free tier? | Note |
|---|---|---|---|---|
| Gemini 3.8 Flash | $0.75 | $3.75 | yes | doubles to $1.50 / $7.50 on 1 Jan 2027 |
| Gemini 3.5 Flash-Lite | $0.30 | $2.50 | yes | |
| Gemini 3.1 Flash-Lite | $0.25 (audio $0.50) | $1.50 | yes | |
| Gemini 4 Hydrogen | $1.50 | $7.50 | yes | newest family; not yet in Cutroom's price table |
| Gemini 4 Carbon / Argon | $2.00 | $10.00 | no | both double on 1 Dec 2026 |
| Gemini 3.1 Pro Preview | $2.00 | $12.00 | no | |
| Gemini 3.8 Flash TTS | $0.50 text | $9.00 audio (about $0.00225 per 10 s) | yes | doubles in 2027 |
| Gemini 3.8 Flash-Lite TTS | $0.50 text | $6.00 audio (about $0.0015 per 10 s) | yes | doubles in 2027 |
| Nano Banana 2 Lite (image) | - | about $0.034 a 1K picture | no | |
| Nano Banana 2 (image) | - | about $0.067 (1K) / $0.101 (2K) a picture | no | |
| Nano Banana Pro (image) | - | about $0.134 (1K/2K) a picture | no | best text in pictures |

Google Search grounding on Gemini 3 and newer: 5 000 free requests a month. Free-tier limits are no longer published
per model; recent reports (late 2026, unverified) say about 20 requests a day for the Flash models and about 500 a day
for Flash-Lite. **Free-tier data may be used to improve Google's products; paid-tier data is not** (the pricing page
says so). New AI Studio accounts are prepaid (reported: $10 minimum, credits expire after 12 months) and projects can
have a monthly spend cap.

**Video understanding cost.** Gemini 3 counts about 70 tokens per frame at low media resolution at 1 frame a second
plus 25 tokens a second of audio - about 95 tokens a second, about 342 000 tokens for one hour (my sum from Google's
media-resolution table; check with a real request). On 3.8 Flash that is about $0.26 an hour of video; on 3.5
Flash-Lite about $0.10.

**What $10 a month buys (worked example at today's 3.8 Flash prices):**

| Work | Size | Cost each | Count | Total |
|---|---|---|---|---|
| Auto Edit plan of a one-hour Bayan (packed transcript in, plan out) | about 60 000 in, 6 000 out | about $0.07 | 40 | $2.80 |
| Whole-video "watch" pass (low resolution, one hour) | about 350 000 in, 5 000 out | about $0.28 | 10 | $2.80 |
| Thumbnail candidates (Nano Banana 2, 1K) | 1 picture | $0.067 | 30 | $2.00 |
| Narration voice (3.8 Flash TTS) | 1 hour of speech | about $0.81 | 2 hours | $1.62 |
| Titles, descriptions, hashtags, caption translation | small | - | many | about $0.40 |
| **Total** | | | | **about $9.60** |

From January 2027 the same work costs about twice as much on 3.8 Flash; Flash-Lite stays cheaper. Cutroom's estimate
already applies `later` prices by date.

**Why it matters here.** Bayans are long (one to two hours); a whole-video watch in one request sees the speaker's
gestures, the audience, the slides and the sound together, which the current 8-frame vision cannot. Shorts selection
(R18 ranking) benefits most. Thumbnails, narration and translation come from the same key, so the owner manages one
account.

**Urdu / Arabic.** Gemini reads and writes Urdu and Arabic well in practice; ElevenLabs' own (vendor) Urdu table put
Gemini 2.0 Flash at 12.5% word error rate on FLEURS against 46.6% for Whisper large-v3 - old models and a competitor's
numbers, but it suggests Gemini's Urdu listening is far better than Whisper's. Gemini TTS lists Urdu (ur-PK) as
"Preview" in the Cloud docs; the 3.8 Flash TTS page claims 130 languages. **Test with the owner's own lines before
relying on it.**

**Gap and work.** Add "send the video" to the vision task (Gemini File API upload, low media resolution, the video's
own audio), a TTS call, and bring Nano Banana from the Asset Hub to the main thumbnail tool. Update the price table
(Gemini 4 family, image and TTS unit prices). Effort M. Confidence: high on price, medium on Urdu TTS quality.

Sources: aistudio.google.com/docs/pricing (read 13 Nov 2026); ai.google.dev/gemini-api/docs/media-resolution;
blog.google "more control over Gemini API costs" (2026); ai.google.dev/gemini-api/docs/billing; scriptbyai.com
Gemini free-tier limits (late 2026, unverified); cloud.google.com/text-to-speech/docs/gemini-tts.

### 2.3 Voice: narration and scratch voice (rank 3)

There is no TTS in Cutroom today, and the 11 November research skipped Piper because it has no Urdu voice. Local
Urdu TTS options are weak or not free for commercial use (Meta's MMS-TTS is CC BY-NC). So this is a place where a
paid or free-credit service adds something the PC cannot.

| Service | Price (date) | Free | Urdu | Arabic | What $5 buys | Notes |
|---|---|---|---|---|---|---|
| **Gemini 3.8 Flash TTS** | $0.00225 per 10 s of audio (13 Nov 2026; doubles 2027) | free tier (data may train Google) | ur-PK "Preview"; 130 languages claimed | yes | about 6 hours | Cheapest by far; steerable style by prompt |
| **ElevenLabs API (pay as you go)** | v3 / v4 $0.08, v4 Turbo / Flash $0.04 per 1 000 characters (elevenlabs.io/pricing/api, read 13 Nov 2026) | 10 000 credits a month, **not for commercial use** | **v3: yes** (official list); Multilingual v2: no | v3 and v2: yes | about 60 000 characters = about 60-70 minutes | Best expressiveness; instant voice clone of the owner's own voice from Starter |
| **ElevenLabs Starter / Creator** | $6 (30 000 credits, about 30 min) / $22 (121 000 credits, about 121 min) a month | - | as above | as above | - | Plans include a commercial licence; pay-as-you-go is cheaper per minute for light use (verify at sign-up that the API rates apply without a plan) |
| **Azure AI Speech, free tier F0** | free: 500 000 neural characters and 5 hours of speech-to-text a month; paid about $16 per million characters (third-party, unverified) | yes, renews monthly | yes (ur-PK Uzma, Asad neural voices) | yes, many | free | Needs an Azure account; a strong **free** fallback for Urdu narration |
| **Cartesia Sonic** | Pro about $4-5 a month for 100 000 credits (reported May-Oct 2026) | personal use only | not confirmed | not confirmed | - | Built for real-time agents; skip unless Urdu is confirmed |

**Why it matters.** Documentaries need narration; Shorts often need a hook line read over B-roll; a scratch voice lets
the owner time an edit before recording the real voice. An instant clone of the **owner's own voice** (ElevenLabs
Starter) lets him fix one wrong word in a recorded narration without re-recording.

**Islamic and ethical rules (must be built in, not left to the user):**
- **Never synthesise Quran recitation.** Before any TTS request, run the text through the existing Tanzil verse
  matcher; if Arabic Quran text is found, refuse that part with a sentence and offer to insert a real recitation
  instead. This extends the "recitation is protected" rule.
- **No voice clone of a scholar or any other person** without that person's recorded consent; Cutroom should only
  allow cloning from a recording the owner marks as "my own voice" (ElevenLabs also requires a consent check).
- Mark the clip as AI voice in its provenance, and set YouTube's "altered or synthetic content" flag when a realistic
  synthetic voice is used (the publishing extension sends the video status; check the current Data API field).

**Integration.** A "Generate Voice" command on a text clip or a script line: choose the service and voice, estimate,
generate a WAV into the project's media folder, place it on an audio track with one undo. Free path: Azure F0 if
connected, otherwise "record this line" with a countdown on the owner's microphone (Cutroom already records). Effort
M. Confidence: high on prices, medium on Urdu quality (test required).

Sources: elevenlabs.io/pricing and elevenlabs.io/pricing/api (read 13 Nov 2026);
elevenlabs.io/docs/help-center/other/what-languages-do-you-support (v3 lists Urdu and Arabic); Azure Speech pricing
pages (F0 allowances); cloudtalk.io and pricingsaas.com Cartesia pricing (May-Oct 2026).

### 2.4 Cloud transcription (rank 4) - needs the owner's decision

Decision X7 says Mixed keeps transcription on the PC, and ai_budget says "Transcription never uses a language model".
This research found that cloud speech-to-text is now so cheap that the question is no longer money but **privacy and
speed**: an hour of Bayan costs between 4 and 26 cents.

| Service | Price per audio hour | Free | Urdu | Arabic | Notes |
|---|---|---|---|---|---|
| **Groq Whisper large-v3 turbo** | $0.04 (groq.com/pricing; Oct 2026 snapshot) | free tier with rate caps | same as Whisper | same as Whisper | The same model as local Whisper, about 200x real time: a one-hour Bayan in well under a minute. Value is **speed**, not accuracy. 100 MB file limit (send compressed mono audio) |
| **Deepgram Nova-3** | about $0.26 batch ($0.0043 a minute, reported) | **$200 sign-up credit, no card** (expiry disputed: one year or none) | yes, monolingual `ur` (Feb 2026, improved Aug 2026) | yes, 17 variants | $200 is several hundred hours - effectively free for a year |
| **ElevenLabs Scribe v3** | $0.20 (official page, 13 Nov 2026) | small free credit | yes (vendor claims good Urdu) | yes | Word times, speaker labels, audio events |
| **Soniox** | about $0.10 async | trial credit | yes; vendor claims very low Urdu error | yes | Handles Urdu-English code switching mid-sentence (vendor claim) |
| **AssemblyAI Universal** | $0.15 (Universal-2) - $0.21 (3.5 Pro) | free hours on sign-up | Universal-3.5 Pro covers only 18 languages; Urdu not confirmed | not confirmed | Skip for Urdu until confirmed |
| **Mistral Voxtral 3** | about $0.21 ($0.0035 a minute, reported Oct 2026) | - | not confirmed | not confirmed | Open weights exist for older Voxtral - interesting for local later |
| **OpenAI gpt-transcribe** | about $0.27 ($0.0045 a minute, reported) | - | yes | yes | whisper-1 and gpt-4o-transcribe reportedly removed 26 Feb 2027 - do not build on them |
| **Gemini audio** | about $0.06-0.11 an hour of audio input on Flash-Lite | free tier | good (see 2.2) | good | Text quality high, but its own timestamps are rough |
| **Speechmatics** | $0.13-0.24 | changed in Aug 2026 to a one-time $100 credit (reported) | listed | listed | Free tier no longer renews |

**Honest note on accuracy.** There is **no independent 2026 Urdu benchmark**. Every Urdu number found comes from a
vendor's own page (ElevenLabs, Soniox) and the ElevenLabs pages even contradict themselves (3.1% vs 14.4% WER for
the same model). The right method: the owner picks 10 minutes of his own Bayans and Cutroom runs each connected
service on it once and shows the differences beside the local Whisper result. Cutroom could make this a "Compare
transcription services" button that costs a few cents.

**The design that fits Cutroom.** Cutroom already has a forced aligner (0ca3b18) that gives exact word times for any
text. So a cloud service only needs to return **good text**; Cutroom aligns it locally. This also means Gemini (good
text, weak times) is a valid transcription source. The Quran rule stays: verses come from Tanzil, not from any
transcription service.

**Free path:** local Whisper (unchanged). **Paid path:** only when the video's mode is Paid (or a new owner-approved
Mixed row "transcription: cloud"), with a consent notice "the audio of this recording will be sent to <service>".
Effort M. Confidence: high on prices, low on Urdu accuracy until tested.

Sources: groq.com/pricing; console.groq.com/docs/speech-to-text; deepgram.com/learn/speech-to-text-for-hebrew-persian-urdu-on-nova-3
(Feb 2026); developers.deepgram.com/changelog/2026/8/17; deepgram.com/blog/nova-3-arabic-speech-to-text-production-grade-stt;
deepgram.com/pricing; elevenlabs.io/pricing/api; soniox.com/speech-to-text/urdu; activepieces.com AssemblyAI pricing
(2026); eesel.ai Voxtral 3 pricing (Oct 2026); diyai.io OpenAI transcription pricing (Oct 2026); usagepricing.com
Speechmatics free-tier change (Aug 2026).

### 2.5 Caption translation with a glossary (rank 5)

**What it is.** Translating caption text Urdu <-> English (and Arabic quotations into Urdu / English) with the LLM key
already connected, in scenes with a running summary and a glossary of names and Islamic terms - the llm-subtrans idea
the 11 November research marked ADOPT-IDEA (plan v2 section 5.2, deferred row "translation").

**Why an LLM and not DeepL or Google Translate.**
- DeepL API Free gives 500 000 characters a month and Pro is $5.49 a month plus $25 per million characters (G2, Jan
  2026), but **Urdu is not confirmed in DeepL's language list** (a 2026 guide names Urdu as unsupported). Arabic is
  supported.
- Google Cloud Translation has 500 000 free characters a month (as a $10 monthly credit, needs a billing account),
  then $20 per million. It supports Urdu, but it does not know the owner's glossary well (Allah, Rasulullah, salat,
  names of scholars).
- An LLM with the glossary costs about $0.01-0.03 for a one-hour Bayan's captions on Gemini Flash or Claude Haiku
  5.5 ($0.10 / $0.50 per million tokens, reported Oct 2026), and keeps honorifics (for example "ﷺ" after the
  Prophet's name) and terms the owner chooses.

**Rules.** Quran verses are **never machine-translated**: their translation line comes from Tanzil's verified
translations (Kanzul Iman for Urdu as decided; an English translation must be chosen by the owner and its licence
checked). Hadith quotations are flagged for the owner's review. Free path: Cutroom's local model (Qwen 4B is slow but
works for short Shorts captions). Effort M. Confidence: high.

Sources: g2.com DeepL API pricing (Jan 2026); neuraplus-ai.github.io DeepL guide (2026); cloud.google.com/translate/pricing;
techenclave.com Claude Haiku 5.5 launch (Oct 2026).

### 2.6 Thumbnails and still pictures (rank 6)

Already working in the Asset Hub through Gemini. The value is to bring it to the thumbnail step of the main app:
2-4 candidates from the video's title and a frame of the speaker (image editing: "put this frame on a dark blue
background with space for Urdu text on the right"), then Cutroom draws the Urdu / Arabic text itself (models still
misspell Urdu and Arabic script - never let the model draw the text). Prices: Nano Banana 2 Lite about $0.034, Nano
Banana 2 about $0.067 (1K), Nano Banana Pro about $0.134 a picture (13 Nov 2026). **Free path:** Cutroom's own
template thumbnails from a frame (no model). Islamic rule: no generated pictures of prophets, companions or angels,
and no generated Kaaba / Quran pages presented as real; ask the owner about generated people and animals (question
3 below). Effort S-M. Confidence: high.

### 2.7 OpenRouter preset (rank 7)

OpenRouter is one key for hundreds of models through an OpenAI-compatible API, which Cutroom's `openai_compatible`
provider can already call (endpoint `https://openrouter.ai/api/v1`). A preset adds the endpoint, a model picker from
OpenRouter's model list (which includes prices, so Cutroom's price table can be filled automatically and dated), and a
balance from its credits endpoint. Free models: reported 50 requests a day, 1 000 a day after buying $10 of credits;
a 5.5% fee on credit purchases (reported Oct 2026). Value: the owner can try DeepSeek V4, Qwen, Mistral or Llama for
cents without new accounts. **Caution:** free models on OpenRouter may log prompts; DeepSeek's own API stores data in
China and its prices changed more than tenfold in 2026 (InfoWorld) - fine for public text like titles, not for
private recordings. Effort S. Confidence: medium (fees reported by third parties).

Sources: openrouter.ai/pricing; openrouter.ai/docs/faq; dupple.com OpenRouter pricing (2026); infoworld.com
"DeepSeek raises some V4 prices by more than 10x" (2026).

### 2.8 Cloud backup (rank 8)

A lost laptop loses years of Bayans. Backblaze B2: first 10 GB free, then about $6.95 per TB a month (most 2026
sources), free download up to 3x what is stored. Cloudflare R2: 10 GB free, $15 per TB a month, no download fees.
Both speak the S3 protocol, so one small client (or rclone, MIT licence, called as a separate program) covers both.
Design: "Back up projects" (small: project files, styles, brand kits, the AI ledgers) on every save, free within 10 GB;
"Back up media" optional per folder with the monthly cost shown (100 GB about $0.70 on B2). Encrypt before upload with
a passphrase only the owner knows. Effort M. Confidence: high.

Sources: upstash.com/blog/backblaze-b2-pricing-explained-2026 (Oct 2026); leanopstech Cloudflare R2 pricing 2026;
tech-insider.org R2 vs S3 vs B2 (2026).

### 2.9 Generated B-roll (rank 9) - the planned "Generate" extension

| Route | Price (date) | What $5 buys |
|---|---|---|
| Veo 3.1 Fast through the Gemini key | $0.10 a second at 720p, $0.12 at 1080p (read from Google, Sep 2026, reported) | about 6 clips of 8 s |
| Runway API Gen-4 Turbo | 5 credits = $0.05 a second; Gen-4.5 $0.12 a second; $10 minimum top-up (Oct 2026, reported) | about 20 clips of 5 s |
| fal.ai Kling 2.5 Turbo Pro | about $0.07 a second | about 14 clips of 5 s |
| fal.ai Wan 2.5 (480p) | about $0.05 a second | about 20 clips of 5 s |
| Gemini Omni 1.2 Flash (video) | about $0.07 a second at 720p (Google page, 13 Nov 2026) | about 14 clips of 5 s |

**Why it matters, honestly.** For documentaries, generated establishing shots (a desert at dawn, an old city street,
rain on a window, a lamp in a mosque without people) fill gaps that stock sites lack. For Bayans it adds little.
Generated "historical" scenes in a documentary can mislead viewers: label them "illustration" on screen and in
provenance. **Free path (already built):** Pexels / Pixabay / Unsplash video search, and a slow push-in on a still
picture. The 8 GB laptop cannot run these models locally. Islamic rules as in 2.6, plus no AI music (the Islamic audio
rule should also block ElevenLabs Music and similar - only nasheeds). Use fal.ai as the single integration (one key,
many models, pay per use, prepaid), with Veo through the Gemini key as a second route. Effort M-L. Confidence: medium
(prices move monthly).

Sources: fal.ai/pricing; fal.ai/explore/text-to-video-apis; developersdigest.tech Runway (Oct 2026); benchlm.ai
Veo pricing (Sep 2026); aistudio.google.com/docs/pricing.

### 2.10 Small extras (rank 10)

- **ElevenLabs Voice Isolator**: $0.12 a minute (official page). Very good on crowd and fan noise, but an hour of
  Bayan costs $7.20 - use only for a Short or a ruined section. Free path: RNNoise and the speech map (already built).
- **Auphonic**: 2 hours a month free (with an Auphonic jingle reported on free productions), about $11-13 a month for
  9 hours; has an API. Its value (levelling, loudness, noise) overlaps what Cutroom already does locally (79e5ebe,
  908e24b). Skip.
- **Modal**: the free Starter plan includes $30 a month of compute (several sources; one review disputes it), about
  27 hours of a T4 GPU. It could run heavy open models (voice / music separation, upscaling, large Whisper) on the
  owner's own account, but needs a deployment script and a Modal account - effort L. **RunPod serverless** 16 GB
  class about $0.00016 a second (docs). Keep both for later.

---

## 3. Where Cutroom is already ahead or on par

- **Per-video USD budget with a stop before overspending and a ledger an undo cannot erase** - commercial editors
  (Descript, CapCut, Premiere's AI features) sell credits but do not show a per-video estimate before each request.
- **Bring-your-own-key for Claude, Gemini and OpenAI with consent notices for text and frames** - on par with the best
  open-source tools, ahead of most.
- **Local-first with a free path for every feature** - the Asset Hub's placeholder card and free stock search already
  follow the pattern this report asks for everywhere.
- **Forced aligner** - lets Cutroom use any cloud text source while keeping exact word times on the PC; most tools
  depend on the cloud's own timestamps.
- **Quran text only from Tanzil** - no cloud service offers this; it must stay the rule for transcription, TTS and
  translation.
- **YouTube publishing through the free Data API** - no paid scheduler is needed. (Reported: since mid-2026 uploads
  have their own daily limit of about 100 `videos.insert` calls instead of costing 1 600 of the 10 000 daily units;
  check the Cloud Console quota page.)

---

## 4. Things to avoid, and why

- **Storyblocks API** - API access is Enterprise only, quote-based. **Envato Elements** - no public API on any plan;
  unofficial download bots break its terms. **Artgrid** - no API. If the owner buys any of these, he downloads by hand
  and Cutroom records the licence in provenance; do not automate.
- **Adobe Podcast Enhance** - no public API (Adobe's own staff, 2025; still none found in 2026).
- **Dolby.io Media Enhance** - documentation still online, but no sign of activity since 2021; status unclear. Skip.
- **ElevenLabs Free plan for published videos** - not licensed for commercial use, and YouTube monetisation counts.
  Use pay-as-you-go or Starter.
- **Monthly plans with credits that reset** (ElevenLabs Creator $22, Auphonic recurring credits) when use is light -
  pay-as-you-go or prepaid credit is cheaper and cannot be wasted.
- **Free Gemini or OpenRouter free models for private recordings** - free-tier data may be used for training. Fine
  for titles and public text; the existing notice should also appear in the Connections page.
- **DeepSeek's own API for private material** - data stored in China; prices changed more than tenfold in 2026.
- **Building on OpenAI's whisper-1 / gpt-4o-transcribe** - reported to be removed from the API on 26 February 2027.
- **Speechmatics for the "free" plan** - the monthly free hours were replaced by a one-time credit (reported Aug 2026).
- **AI music generation** (ElevenLabs Music, Suno, Udio) in Islamic videos - against the nasheeds-only rule.
- **TTS or voice cloning of Quran recitation or of a scholar's voice** - see 2.3.
- **Any key shipped inside Cutroom** - a GPL app's source is public; every key must be the user's own.
- **Resellers and "unlimited" wrappers** of Veo / Kling / Sora - unclear terms and key leakage. Use the official API or
  fal.ai. (Sora 2's API was shut down on 24 September 2026, per plan v2.)

---

## 5. Open questions for the owner (each with a default)

1. **Cloud transcription.** Decision X7 keeps transcription on the PC. May a video in **Paid** mode send its audio to
   a cloud speech service (much faster, probably better Urdu)? *Default: no change to X7; offer cloud transcription
   only as a per-video choice in Paid mode, off until you turn it on, and first a one-time "Compare transcription
   services" test on 10 minutes of your own Bayan.*
2. **Your monthly total.** $10 (Gemini only) or $20 (Gemini + ElevenLabs + a little generated B-roll)? *Default:
   about $15 - Gemini $10 prepaid, ElevenLabs $5 pay-as-you-go, Deepgram's free credit, B2 backup about $1.*
3. **Generated people and animals.** May generated pictures and B-roll show people or animals (never prophets,
   companions or angels)? *Default: landscapes, buildings, objects and nature only.*
4. **AI voice.** Narration with an AI voice in published videos, or only as a scratch voice before you record?
   Clone your own voice for fixes? *Default: scratch voice and your own cloned voice only; never another person's
   voice; never Quran recitation.*
5. **Prepaid only.** Should Cutroom only offer services that can be prepaid (a hard limit you control)? *Default:
   recommend prepaid first, allow others with a warning.*
6. **Where keys live** (open question 28): DPAPI (today) or Windows Credential Manager? *Default: DPAPI.*
7. **AI sound effects** (whoosh, ambience) in Islamic videos - allowed? *Default: allowed only if not musical;
   ask per video.*
8. **Free Gemini key for public text** (titles, descriptions, hashtags) even though Google may use it for training?
   *Default: allowed for public text only, never for transcripts or frames of private recordings.*

---

## Sources (all read 13 November 2026 unless a date is given)

- Google AI Studio pricing: https://aistudio.google.com/docs/pricing
- Gemini media resolution: https://ai.google.dev/gemini-api/docs/media-resolution
- Gemini cost controls (2026): https://blog.google/innovation-and-ai/technology/developers-tools/more-control-over-gemini-api-costs/
- Gemini billing tiers: https://ai.google.dev/gemini-api/docs/billing ; https://tokencost.app/blog/gemini-api-billing-caps-2026
- Gemini free-tier limits (late 2026, unverified): https://www.scriptbyai.com/gemini-api-free-tier-limits/
- Gemini TTS languages: https://cloud.google.com/text-to-speech/docs/gemini-tts ; https://ai.google.dev/gemini-api/docs/models/gemini-3.8-flash-tts
- ElevenLabs plans: https://elevenlabs.io/pricing ; API prices: https://elevenlabs.io/pricing/api
- ElevenLabs languages: https://elevenlabs.io/docs/help-center/other/what-languages-do-you-support
- ElevenLabs Urdu STT page (vendor numbers): https://elevenlabs.io/speech-to-text/urdu
- Azure Speech pricing: https://azure.microsoft.com/pricing/details/cognitive-services/speech-services
- Cartesia pricing (May-Oct 2026): https://www.cloudtalk.io/cartesia-pricing/ ; https://pricingsaas.com/companies/cartesia
- Groq pricing: https://groq.com/pricing ; https://console.groq.com/docs/speech-to-text
- Deepgram: https://deepgram.com/pricing ; https://deepgram.com/learn/speech-to-text-for-hebrew-persian-urdu-on-nova-3 ; https://developers.deepgram.com/changelog/2026/8/17 ; https://deepgram.com/blog/nova-3-arabic-speech-to-text-production-grade-stt
- Soniox Urdu: https://soniox.com/speech-to-text/urdu
- AssemblyAI pricing (2026): https://www.activepieces.com/blog/assemblyai-pricing-2026-rates-and-add-on-costs
- Mistral Voxtral 3 (Oct 2026): https://www.eesel.ai/blog/voxtral-3-pricing
- OpenAI transcription (Oct 2026): https://diyai.io/ai-tools/speech-to-text/openai-whisper-api-pricing-2026/
- Speechmatics free-tier change (Aug 2026): https://www.usagepricing.com/blueprint/activity/speechmatics-2026-08-04-free-tier-signup-credit
- DeepL API (Jan 2026): https://www.g2.com/products/deepl-api/pricing
- Google Translation pricing: https://cloud.google.com/translate/pricing
- Claude Haiku 5.5 (Oct 2026): https://techenclave.com/news/items/claude-haiku-5-5-launches-with-0-10-input-pricing-for-shorter-prompts
- DeepSeek prices (2026): https://www.infoworld.com/article/4209439/deepseek-raises-some-v4-prices-by-more-than-10x-as-ai-demand-strains-capacity.html
- OpenRouter: https://openrouter.ai/pricing ; https://openrouter.ai/docs/faq ; https://dupple.com/learn/openrouter-pricing
- fal.ai: https://fal.ai/pricing ; https://fal.ai/explore/text-to-video-apis
- Runway API (Oct 2026): https://www.developersdigest.tech/models/video-generation/runway
- Veo 3.1 Fast (Sep 2026): https://benchlm.ai/media-pricing/veo
- Auphonic: https://auphonic.com/pricing ; https://auphonic.com/help/web/pricing_faq.html
- Adobe Podcast API: https://community.adobe.com/t5/adobe-podcast-discussions/podcast-api-to-clean-audio-using-ai/m-p/15176775
- Dolby.io Media APIs: https://docs.dolby.io/media-apis
- Storyblocks API: https://developer.storyblocks.com ; Envato Elements: https://help.elements.envato.com/hc/en-us/articles/360000621663
- Pexels API: https://www.pexels.com/api/documentation/ ; Pixabay API: https://pixabay.com/api/docs/
- Modal pricing (2026): https://www.activepieces.com/blog/modal-labs-pricing-2026-gpu-rates-plans-and-credits ; RunPod: https://docs.runpod.io/serverless/pricing
- Backblaze B2 (Oct 2026): https://upstash.com/blog/backblaze-b2-pricing-explained-2026 ; Cloudflare R2: https://tech-insider.org/cloudflare-r2-vs-s3-vs-backblaze-b2-2026
- YouTube Data API quota: https://developers.google.com/youtube/v3/determine_quota_cost ; https://sociavault.com/blog/youtube-data-api-quota-2026
- YouTube auto dubbing: https://blog.youtube/creator-and-artist-stories/youtube-auto-dubbing-explained/
