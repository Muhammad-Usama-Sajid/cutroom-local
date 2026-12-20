# 01 - AI video editing products in 2025-2026: what the market leaders ship, and what Cutroom lacks

Research date: 13 November 2026. Researcher: topic 01 of the deep research.

How this was done: about 45 web searches and 20 page reads (official changelogs, help centres, pricing pages,
trade press such as Newsshooter, ProVideo Coalition, Digital Production, RedShark, No Film School, Larry Jordan,
and Adobe / Blackmagic community forums). I checked every claim I could against the vendor's own page. Many
"review" sites are affiliate or AI-written; where only those exist I say "unverified". The shared web-search budget
ran out near the end, so a few items (Captions.app's language list, Riverside's prices, open-source eye-contact
models) are not fully checked; they are marked.

Cutroom status was checked against `CAPABILITY_REGISTER.csv`, `reports/source/plan_v2_content.py` (sections 6.3-6.6,
NEW_MODULES, PHASE_C), `docs/DECISIONS.md` and `git log` (last 60 commits).

---

## The big finding first

**For Urdu and Arabic, the market leaders are weak - and Cutroom is already ahead.**

| Product | Urdu speech-to-text | Arabic speech-to-text | Caption translation into / from Urdu / Arabic | Right-to-left captions on the video |
| --- | --- | --- | --- | --- |
| Descript | No (26 languages, "every supported language is written in the Latin alphabet") | No | No - its 67 caption-translation languages include neither | Not mentioned |
| Adobe Premiere 26.x | No (Adobe staff, Sept 2025; still missing Oct 2026 per forum) | No (forum complaints Jan and Oct 2026) | Arabic not in the 27 caption-translation languages | Long history of reversed / broken Arabic in captions; "universal text engine" since 22.1.1, bugs still reported in 2025 |
| DaVinci Resolve 21 | Not listed | Only through a 1.76 GB **beta** "extended transcription" download, Studio only | No translation tool | Old forum reports of Arabic vanishing in subtitles with a stroke |
| Final Cut Pro 12.3 | No | No | No | "Generate Captions" is **U.S. English only** |
| OpusClip | No | No | - | Help centre: "we do not support any languages that read right to left, including Hebrew, Kurdish, Arabic or Persian" |
| Submagic | Not in its list | Yes (Arabic generator page) | "AI Translate captions" exists | Nothing said about RTL |
| CapCut | Unclear | Yes (likely) | Video translator (Pro) | Many tutorials on fixing reversed / disconnected Arabic; vendor says it improved |
| Cutroom | Yes (Whisper offline, Urdu / Arabic spelling folding `speech.text-fold`) | Yes | Not yet (planned P3) | Yes - Qt text layout gives real bidi and shaping (`m2.graphic.bidi`, graphics_renderer.py), Quran verses from Tanzil |

So the gap for this owner is **not** basic Urdu / Arabic captioning - Cutroom already beats Premiere, Descript, Final
Cut and OpusClip there. The real gaps are the things the leaders do on top: translation of captions, emphasis
animation, studio-quality voice cleanup, search inside footage, click-to-track masks, music fitted to length, and
agent conveniences (saved skills, plan preview).

Sources: [Descript languages](https://help.descript.com/script-editing/supported-transcription-languages.md),
[Descript caption translation](https://help.descript.com/repurpose/translate-captions.md),
[Adobe forum - Arabic STT, Oct 2026](https://community.adobe.com/feature-requests-730/formal-complaint-regarding-the-absence-of-arabic-speech-to-text-support-in-adobe-premiere-pro-1645109),
[Adobe forum - Urdu](https://community.adobe.com/feature-requests-730/add-urdu-language-option-in-premiere-pro-speech-to-text-feature-1328728),
[Adobe forum - RTL captions reversed](https://community.adobe.com/t5/premiere-pro-discussions/srt-import-with-right-to-left-language-e-g-hebrew-arabic-text-is-reversed/m-p/15179377),
[Premiere 25.2 caption translation, 27 languages (Apr 2025)](https://www.newscaststudio.com/2025/04/03/adobe-brings-generative-extend-media-intelligence-to-premiere-pro),
[Resolve subtitles / Arabic add-on](https://tryuncle.com/learn/davinci-resolve/subtitles),
[Blackmagic forum - Arabic RTL](https://forum.blackmagicdesign.com/viewtopic.php?p=845503),
[Final Cut Pro 12.3 (Larry Jordan, 4 Jul 2026)](https://larryjordan.com/articles/new-features-in-apple-final-cut-pro-12-3/),
[OpusClip RTL](https://help.opus.pro/docs/article/does-opusclip-support-languages-right-left),
[Submagic languages](https://submagic.co/languages-supported).

---

## 1. Top 10 recommendations (ranked by value to this owner divided by effort)

| Rank | Item | Gap in Cutroom | Licence | Hardware | Effort | Value |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | **Caption translation Urdu <-> English (and Arabic for non-Quran speech), with an Islamic-terms glossary, bilingual two-line captions** | Planned only as P3 "Caption translation" (deferred row `deferred.translation-dubbing`) | Own code; engine = the video's AI mode (local LLM / paid API) or IndicTrans2 (MIT code and weights) | Local LLM 4B Q4 (~3 GB RAM) or IndicTrans2-200M distilled on CPU via CTranslate2; or cloud at a few cents per video | M (12-20 h as planned) | Very high: every Urdu Bayan / Short gets an English audience; Premiere and Descript cannot do Urdu at all |
| 2 | **Automatic keyword emphasis in word captions** (key words coloured / scaled / boxed; Allah's names, numbers, key terms; works right-to-left) | Word-by-word caption animation is built (`m2.caption-word-animation`); automatic choice of emphasis words is missing | Own code | CPU; optional small LLM pass | S-M (1-3 days) | High for Shorts: this is the most copied "Submagic / Captions / Descript Animate Text" look |
| 3 | **"Save this edit as a skill"** - turn a finished Complete Edit (its command list + settings) into a reusable named skill, combinable with notes (Descript Underlord Skills, Oct 2026) | Partly built: Learn writes a style skill (skills.py `write_skill`), recipes exist; no "save my last edit's steps as a skill" | Own code | None | S-M | High: one-click "Friday Bayan" or "Quran Short" recipe |
| 4 | **Enhance Speech (DeepFilterNet) as render-and-replace** - the "Studio Sound" every competitor has | Planned (Phase C "Enhance speech (DeepFilterNet)", 10-14 h); RNNoise built (908e24b) | MIT / Apache-2.0 (DeepFilterNet; already in plan_repos.json) | CPU real-time on 4 cores | M | High: mosque echo, fans, crowd noise in Bayans |
| 5 | **Music / nasheed fitted to length** (Resolve AI Music Editor / Extender): shorten or extend a nasheed to the edit's length by cutting at phrase / beat boundaries with crossfades | Missing (beat markers planned P3) | Own code (NumPy self-similarity; librosa ISC if wanted) | CPU | M (2-4 days) | Medium-high: every Short with a nasheed bed; avoids cutting mid-word in a vocal nasheed |
| 6 | **One-click Auto Colour for a whole sequence** (Premiere Color Mode "Auto Color", FCP 12.3 "Match Color") | Partly built: grey-world auto white balance, Match Colour to reference (64db7b1); no one-click exposure + WB + match across all clips | Own code (FFmpeg / native colour) | CPU | S | Medium: mixed mosque lighting, two cameras |
| 7 | **Footage search by meaning, faces off by default** (Premiere Media Intelligence on-device, Resolve IntelliSearch, Descript Search, FCP transcript search) | Planned (C9 "Semantic media index", 55 h); transcript search built (Basic) | SigLIP 2 (Apache-2.0) as planned | CPU embedding of 1 frame per shot is fine on 8 GB | L | Medium-high for documentaries and a growing Bayan archive |
| 8 | **Click-to-track Object Mask** (Premiere 26 Object Mask, Resolve Magic Mask 2, FCP Magnetic Mask / Auto Mask) | Planned (C11, 40-60 h); person masks built and sharpened (1125b80) | Model choice must be Apache / MIT (e.g. EfficientTAM / SAM 2 Apache-2.0 - already in plan_repos) | CPU slow; 4 GB GPU helps | L | Medium: blur faces / number plates / pictures of living beings, colour one object |
| 9 | **A Claude Code / Codex "skill pack" for Cutroom's MCP** (like VEED OpenEdit's `npx skills add`, Resolve 21.1 "Set Up AI Assistants") | MCP server built (d4e3eb7); no one-step setup or packaged agent skill | GPL (own) | None | S | Medium: Claude edits while the owner watches; keeps Cutroom ahead of Resolve (Studio-only) and Premiere (MCP only in 2027) |
| 10 | **Speaker / crosstalk separation for Q&A sessions** (Premiere "Separate Crosstalk" beta, Resolve IntelliCut per-speaker tracks) | Missing; speaker detection built (12913b0); voice / music separation planned P3 | Must check model licences (most good separators are MIT, some research-only) | GPU strongly preferred | L | Medium: questions from the audience over the speaker; low priority vs. the rest |

Not in the top 10 on purpose: eye-contact correction, AI dubbing / voice cloning, avatars, generative B-roll and
generative extend. They are either against the content rules, need a cloud budget for little gain on Bayans, or
need models with non-commercial licences. See section 4.

---

## 2. Detailed findings

### 2.1 Product by product (what matters for Bayans, Shorts, documentaries, Urdu / Arabic)

**Descript (Underlord).** Prices (official page, Nov 2026): Free; Hobbyist $16/month yearly ($24 monthly), 10 h media,
400 AI credits; Creator $24 ($35), 30 h, 800 credits; Business $50 ($65), 40 h, 1 500 credits. Underlord runs on
Claude Sonnet 4.5 by default (Opus for enterprise) since January 2026; over 30% of projects use it (vendor figure).
2026 changes: Revert button under each Underlord reply (10 Feb 2026), "Underlord can think harder" (5 Aug 2026),
and in October 2026: **Underlord Skills** (save a successful edit and rerun it; about 10 built-in skills such as
"create clips" and "translate and dub"), **Generative Layouts** from brand guidelines, **Search** across all
projects, also exposed through Underlord, **MCP and the API**, visual search on Enterprise only, and **Animate
Text** (AI picks words to emphasise and animates them as editable text layers). Long-standing tools: Studio
Sound, Eye Contact, Green Screen, Remove Filler Words, Remove Retakes, Edit for Clarity, Regenerate (AI voice
patches), voice clones, avatars, translation and dubbing in 30+ languages.
For this owner: **unusable for Urdu / Arabic** - no transcription, no caption translation. Its ideas (Skills,
Animate Text, search through MCP) are the ones worth copying.
Sources: [pricing](https://www.descript.com/pricing), [Oct 2026 updates](https://www.descript.com/blog/article/descript-updates-oct-2026),
[changelog Feb 2026](https://feedback.descript.com/changelog/release-roundupfebruary-10th-2026),
[changelog Aug 2026](https://feedback.descript.com/changelog/release-round-upaugust-5th-2026),
[Claude case study](https://claude.com/es/customers/descript).

**Adobe Premiere (the "Pro" was dropped in 26.0, Jan 2026).** Creative Cloud subscription.
- 25.2 (2 Apr 2025): Generative Extend (Firefly, adds frames at clip ends), Media Intelligence (plain-language
  search of footage, models run on the device), Caption Translation (27 languages - not Arabic).
- 26.0 (20 Jan 2026): **Object Mask** - hover, click once, Premiere masks and tracks the object; redesigned shape
  masks; Firefly Boards link; Adobe Stock panel.
- 26.5 (8-10 Sep 2026): **Generative Media Tool** - fill a timeline gap with generated video and/or sound from a
  prompt, using Firefly, Google Veo, Kling, Runway or Luma; Generative Extend for any resolution / aspect;
  Generate Sound Effects (your voice guides the timing), Generate Soundscape and Generate Music (beta);
  **Enhance Audio** (dialogue / music / ambience / effects controlled separately), **Separate Crosstalk**
  (beta), **Dynamic Auto Ducking**, a better audio speed algorithm, **Color Mode** with **Auto Color**.
- MAX (10 Nov 2026): **AI Assistant (beta)** powered by Adobe's Creative Agent - one reviewer saw it sync three
  camera angles into a multicam clip from one instruction; Generative Remove (beta); Firefly assistant with
  **Plan Mode** (review proposed actions first); local **MCP** for Premiere previewed for early 2027.
For this owner: no Urdu / Arabic speech-to-text, weak RTL history, subscription and cloud credits. Ideas worth
copying: Auto Color, Dynamic Auto Ducking (Cutroom has ducking keys already), Enhance Audio, Object Mask.
Sources: [Newsshooter 26.0](https://www.newsshooter.com/2026/01/20/whats-new-in-adobe-premiere-pro-26-0/),
[Fstoppers 26.5, 8 Sep 2026](https://fstoppers.com/news/adobe-adds-generative-video-music-smarter-audio-and-ai-assistant-premiere-and-904515),
[Adobe community 26.5](https://community.adobe.com/announcements-727/what-s-new-in-adobe-premiere-26-5-september-2026-1641187),
[Digital Production, MAX 2026](https://digitalproduction.com/2026/11/10/adobe-max-2026-ai-video-audio-premiere-creative-agent/),
[PetaPixel 26.0](https://petapixel.com/2026/01/20/rebranded-adobe-premiere-26-arrives-with-one-click-object-tracking).

**DaVinci Resolve 20 / 21 / 21.1.** Free version; Studio $295 one time. Resolve 20 (Apr 2025) AI tools:
**IntelliScript** (build a timeline from a script, alternate takes on extra tracks), **Animated Subtitles**,
**Multicam SmartSwitch** (switch angles to the active speaker from audio and lip movement), **Audio Assistant**
(organise, balance and master a whole mix), **IntelliCut** (remove silence, split dialogue per speaker, ADR
lists), **Voice Convert**, **Dialogue Matcher**, **Music Editor / Extender** (fit music to the video's length),
**Detect Music Beats**, Magic Mask v2, Set Extender, Depth Map v2, SuperScale 3x/4x. Resolve 21 (NAB 2026, final
2 Jun 2026): **IntelliSearch** (objects, spoken key words, faces), **Speech Generator** (text to speech - English
only, "very robotic" per Digital Production), CineFocus, Face Age / Reshaper, Blemish Removal, SlateID,
UltraSharpen, Motion Deblur, better UltraNR, subtitle fades and search / replace, emoji and colour fonts in text.
Resolve 21.1 (8 Sep 2026): **native MCP server** - Claude, Claude Code and Codex can analyse projects, organise
media, change settings, build a highlight edit and batch render - **Studio only**; Studio's advanced AI tools need
16 GB VRAM.
For this owner: Resolve's hardware needs (16 GB VRAM) are far above an 8 GB laptop; Arabic only through a beta
add-on; no Urdu. Cutroom already has IntelliScript-like assembly (443b3c6), SmartSwitch-like Follow Speakers
(12913b0), speaker splits, loudness, and an MCP server that is free. Missing: Music Editor, Audio Assistant's
"one-click mix" as a single command, IntelliSearch.
Sources: [Blackmagic press release, 4 Apr 2025](https://www.blackmagicdesign.com/media/partial/release/20250404-02),
[Newsshooter 21 final](https://www.newsshooter.com/2026/06/02/davinci-resolve-21-final-release/),
[Digital Production 21.1, 8 Sep 2026](https://digitalproduction.com/2026/09/08/resolve-21-1-adds-mcp-and-finally-gets-presets/),
[Digital Production, Resolve 21 voices, 17 Aug 2026](https://digitalproduction.com/2026/08/17/hearing-voices-what-can-ai-in-davinci-resolve-21-do-for-you/),
[YMCinema 21.1](https://ymcinema.com/2026/09/17/davinci-resolve-21-1-mcp-ai-assistants-control-edit/).

**Final Cut Pro 11 / 12.** Magnetic Mask (Nov 2024), Transcript Search (12.0, Jan 2026), 12.3 (30 Jun 2026):
**Generate Captions** (on-device, U.S. English only), **Auto Mask** (skin, hair, sky, clothing), **Match Color**,
**Edit Detection** (split a rendered video at shot changes). Mac only. Irrelevant to the owner's platform, but
"Edit Detection" is a nice import helper for re-editing old finished Bayans (Cutroom's scene detection, 76bab06,
could offer the same as "Split at Shot Changes"). Source:
[Larry Jordan 12.3](https://larryjordan.com/articles/new-features-in-apple-final-cut-pro-12-3/),
[Newsshooter 12.0](https://www.newsshooter.com/2026/01/28/final-cut-pro-12-0/).

**CapCut desktop.** Free plus Pro (prices vary by region; one report says the plan changed on 25 Mar 2026 and Pro
now has 1 200 AI credits a month - unverified). Auto captions, caption templates, long video to Shorts, auto
reframe (moved to Pro, official help page), video translator, background removal, retouch, TTS. Arabic text has
a long history of reversed / broken letters; tutorials still teach workarounds. **Terms of service** (12 Jun 2025)
were widely criticised for a broad, royalty-free, sublicensable licence over user content, likeness and voice;
CapCut says the wording was not new. For an Islamic channel whose speaker's face and voice are the asset, this is
a real reason to keep editing local. Sources:
[CapCut help - auto reframe Pro](https://www.capcut.com/help/why-do-i-have-to-pay-for-auto-reframe),
[Digital Camera World on ToS](https://www.digitalcameraworld.com/tech/social-media/capcuts-new-terms-of-service-are-angering-the-internet-and-so-confusing-that-video-editors-are-asking-chatgpt-to-decipher-them),
[TechRadar on ToS](https://www.techradar.com/pro/popular-video-editing-app-capcut-wants-to-use-any-content-you-produce-for-free-forever-heres-what-you-should-know),
[BIGVU on 2026 pricing](https://bigvu.tv/blog/capcut-free-vs-pro-what-2026s-restructure-actually-gives-you/).

**OpusClip.** Free / Starter $15 / Pro $29 a month / Business (official page). ClipAnything (find any moment by
description), ReframeAnything with object tracking (Pro), AI B-roll (stock, image and "Agent Opus" generated
video), AI voice-over, dubbing (25 languages), brand templates, **export to Premiere and Resolve**, editing API,
scheduler API and an **MCP connector** (Pro). **No right-to-left languages at all.** For this owner: useless for
Urdu; its ideas (speaker-based caption colours "coming soon" - Cutroom already has per-speaker captions; XML
export - Cutroom has it). Sources: [pricing](https://www.opus.pro/pricing),
[RTL statement](https://help.opus.pro/docs/article/does-opusclip-support-languages-right-left).

**Submagic.** Yearly prices $12 / $23 / $41 per member a month (Starter / Pro / Business); videos 2 / 5 / 30
minutes long; Magic Clips 5 / 15 / 37 a month; B-roll from free stock, Storyblocks or "movie clips"; auto zoom;
AI caption translation; claims 118 languages (visible list ~54; Arabic yes, Urdu not listed). Its look -
big word-by-word captions with emphasised key words, emoji, auto zooms, swoosh sounds - is the Shorts style
of 2025-2026. Sources: [pricing](https://www.submagic.co/pricing), [languages](https://submagic.co/languages-supported).

**Captions.app (company renamed Mirage, Sep 2025).** 20 M users (vendor, Mar 2026). Chat-based AI editor, "Cappy"
text-message editor (beta, Apr 2026), filler and pause removal, denoise, **AI Eye Contact**, background removal,
**dubbing with lip sync in 30+ languages**, AI avatars (Avatar X, Jul 2026). Pro around $9.99/month, Max
$29.99 (third-party, unverified); users complain credits burn fast. Language list for Urdu not verified (search
budget ran out). Source: [eesel review 2026](https://www.eesel.ai/blog/captions-ai), [captions.ai llms.txt](https://captions.ai/llms.txt).

**Gling.** YouTube talking-head tool: removes bad takes, silences, fillers, noise; titles, chapters, next-video
ideas; top tier has auto framing, multicam and AI B-roll. Free tier 1 h/month; paid from about $15 (unverified).
Cutroom already does all of its core (pause / filler / repeated-take cleanup, chapters from markers in the
publishing extension). Source: [gling.ai/desktop](https://gling.ai/desktop).

**Vizard.** Clipping, auto reframe, subtitles and subtitle translation; **Vizard Agent** (beta, Aug 2026) goes from
an idea / document / URL / footage to a finished video. Prices unclear. Source:
[everydev listing](https://www.everydev.ai/tools/vizard-agent), [Toolradar Oct 2026](https://toolradar.com/tools/vizard/pricing).

**Kapwing.** Browser editor with the **Kai** agent: March 2026 added an **editable agent plan that shows cost,
prompts and models before you confirm**, and multimodal smart crop that keeps the speaker in frame; July 2026 Kai
reads PDFs and pasted links; August 2026 newer models. Translation / dubbing in "Kapwing Studio". Sources:
[release notes Mar 2026](https://www.kapwing.com/help/release-notes-march-2026/),
[Jul 2026](https://www.kapwing.com/help/release-notes-july-2026/), [FAQ](https://www.kapwing.com/help/kapwing-faq/).

**VEED.** VEED 3.0 (Aug 2025) with an AI agent; subtitles in 125+ languages (vendor); dubbing. New and important:
**OpenEdit** (beta, 2026) - an open-source (Apache-2.0) agent pipeline: a coding agent (Claude Code, Codex,
Gemini) writes the edit as **HTML and CSS**, VEED's closed but free renderer (PolyForm Shield) renders it locally
on macOS / Windows / Linux; cloud tools (lipsync, clean audio, TTS) cost credits; installed with one command.
This is the same idea as Cutroom's HyperFrames / Remotion bridge (plan "HyperFrames and Remotion render bridges"),
but its renderer licence is not GPL-compatible for bundling. Sources:
[VEED support - OpenEdit](https://support.veed.io/en/articles/16342833-how-to-use-openedit-veed-s-agent-driven-video-editor),
[VEED newsroom](https://www.veed.io/newsroom/openedit-by-veed).

**Runway (as an editor).** **Aleph 2.0 and Edit Studio** (21 May 2026): give a frame showing the change you want and
it edits the whole video to match - remove / replace objects, relight, change weather, restyle, extend to another
aspect ratio. API about $0.28 per second (OpenRouter listing). Cloud only, paid; for a talk it is overkill, for a
documentary shot it can remove an unwanted object or change a sky. Source:
[Runway news](https://runway.com/news/introducing-aleph-2-and-edit-studio), [OpenRouter](https://openrouter.ai/runway/aleph-2).

**Riverside.** Recording platform with **Co-Creator** (chat editing), **Riverside Agents** (an AI Editor agent that
*proposes an editing plan and applies only what you approve*, an AI Clipper), **Magic Clips**, Magic Segments
(3-10 min), Magic Episodes, Hooks, and an **MCP** so outside agents can search transcripts, cut, export and
schedule. A 2026 review says Magic Clips leaves pauses and fillers in. Prices not verified. Sources:
[Riverside agents](https://riverside.com/university-videos/introducing-riverside-agents),
[Riverside MCP](https://riverside.com/university-videos/the-riverside-mcp-is-here),
[support - AI at Riverside](https://support.riverside.com/hc/en-us/articles/20173322157341).

**Wondershare Filmora 15** (Nov 2025). **AI Mate** (chat assistant that edits and generates), **AI Extend**
(generate up to 8 s before or after a clip), Smart Short Clips, Smart Cutout, AI object remover, AI translation
with lip sync. Sources: [Macworld](https://www.macworld.com/article/3016776/wondershare-filmora-v15-smarter-editing-powered-by-ai-and-built-for-real-creators.html),
[SLR Lounge on AI Extend](https://www.slrlounge.com/filmora-v15s-ai-extend-a-new-tool-for-smoothing-clips-and-stretching-moments/).

**AutoCut / FireCut (Premiere and Resolve plug-ins).** Silence removal, captions, zoom cuts, chapters, podcast
multicam, Shorts. AutoCut about $9.90-19.80 a month; FireCut about $24-34 a month with a 25-hour monthly cap.
They exist because Premiere lacks these basics; Cutroom has them built in. Sources:
[Digital Production on AutoCut, 8 Apr 2026](https://digitalproduction.com/2026/04/08/autocut-brings-ai-cleanup-inside-premiere-pro/),
[FireCut pricing](https://firecut.ai/pricing).

**TimeBolt.** Windows / Mac silence and "um" removal, one-time licence (figures from $120 to $247 - unverified).
Cutroom's speech map (38a76ca) is more advanced (pauses under fan noise, voiced fillers).

**Eddie AI.** Assistant editor for interviews and documentaries: transcript-based rough cuts, **Night Shift** (v3,
NAB 2026) makes rough cuts overnight from raw footage keeping timecode, v4 adds prompt-based B-roll sequences,
montages and music-synced cuts; exports XML to Premiere / Resolve / FCP. Cutroom already has the overnight job
queue (24a7346), Complete Edit and interchange export. Sources:
[CineD NAB 2026](https://www.cined.com/eddie-ai-at-nab-2026-hands-on-demo-and-the-night-shift-mode/),
[RedShark](https://www.redsharknews.com/eddie-ai-v3-night-shift-overnight-rough-cuts-nab-2026).

**New agentic editors of 2026.** **Cardboard** (YC W26, Feb 2026): browser editor plus a free Apple-Silicon Mac app
that keeps footage local, first cut from a prompt, search by meaning; a review says your own Claude Code / Codex
can drive it (unverified). **Mosaic** (YC W25): node canvas of editing steps run by an agent. **Palmier Pro**:
macOS editor "built for agents". **ChatCut**: a Codex plug-in (Jul 2026). **Goldcast** agentic editor for
marketing teams. Pattern: every new editor exposes itself to the user's own coding agent - exactly Cutroom's MCP
direction (R09). Sources: [YC launch](https://www.ycombinator.com/launches/PM3-cardboard-agentic-video-editor),
[Valmera list - aggregator, treat with care](https://valmera.io/alternatives/best-agentic-video-editors).

### 2.2 The recommendations in detail

**R1. Caption translation with a glossary and bilingual captions.**
What: translate a caption track scene by scene (not line by line, so grammar survives), Urdu -> English first,
Arabic speech -> Urdu / English, with a glossary that keeps "Allah", "Rasulullah ﷺ", "Sahaba", names, and
honorifics (ﷺ, رضی اللہ عنہ) as the owner wants; Quran verses never machine-translated - they keep the Tanzil text
and the Kanzul Iman line (R06, Q7, X4). Output either a second caption track, a sidecar SRT per language for
YouTube, or two-line burned captions (Urdu above, English below) - Cutroom already stacks verse + translation, so
the layout exists.
Why: Premiere (27 languages, no Arabic), Descript (67, neither) and Final Cut (English only) cannot do this for the
owner; it is the single largest reach gain for Urdu Bayans and Shorts.
Cutroom: planned P3 "Caption translation" (12-20 h); the register row `deferred.translation-dubbing` keeps dubbing
deferred. Recommend: lift translation (not dubbing) to Phase C now.
Engine options: (a) the video's AI mode - a local LLM (e.g. a 4B model through Ollama) or a paid API with the
per-video budget (a 60-minute Bayan is ~10 000 words, well under $0.10 on a small paid model); (b) IndicTrans2
distilled 200M (MIT code and weights, Urdu supported, CTranslate2 int8 on CPU) for fully offline Urdu <-> English.
Avoid NLLB-200 / SeamlessM4T (CC-BY-NC, non-commercial) - from memory, verify before any decision.
Effort M. Confidence high (gap), medium (local quality for Urdu - needs testing on the owner's recordings).
Source: [IndicTrans2 GitHub](https://github.com/AI4Bharat/IndicTrans2).

**R2. Automatic keyword emphasis in word captions.**
What: pick 1-2 words per caption to emphasise (colour, scale pop, box) by fixed rules first (numbers, names of
Allah and the Prophet ﷺ, words the speaker stresses - louder / longer, which the speech map and delivery tags
already measure), then optionally by the local LLM. Must work right-to-left: the emphasis box follows the Qt
layout's glyph runs, as the highlight boxes do now (media_engine `MAX_HIGHLIGHT_WORDS`).
Why: Submagic, Captions.app and Descript "Animate Text" (Oct 2026) sell exactly this; it is the Shorts look.
Cutroom: animation built, automatic emphasis missing; Style DNA already has "zoom on emphasis".
Effort S-M. Licence: own code. Confidence high.

**R3. Save an edit as a skill.**
What: after a Complete Edit the owner liked, "Save as Skill" writes a SKILL.md with the goals, the command
sequence (as an example plan), the Style DNA values and the owner's notes; skills can be combined (Descript lets
users chain skills and add instructions). Cutroom's skills format (skills.py) and Learn's style skill already
exist, so this is mostly a writer plus a dialog.
Why: the owner repeats the same kinds of videos weekly. Effort S-M. Confidence high.
Source: [Descript Oct 2026](https://www.descript.com/blog/article/descript-updates-oct-2026).

**R4. Enhance Speech (DeepFilterNet).** Already planned (C14). Market evidence: Descript Studio Sound, Premiere
Enhance Audio with separate dialogue / ambience control (Sep 2026), Captions denoise, Resolve Voice Isolation. Keep
the plan; add a "Mix" slider (amount of the original kept) because every competitor that went to 100% got
"robotic voice" complaints. Note: DeepFilterNet removes noise, not much room echo; a mosque's reverb is a separate
problem worth a test. Effort M. Licence MIT / Apache-2.0. CPU fine.

**R5. Nasheed fitted to the edit's length.**
What: Resolve 20's Music Editor shortens or lengthens music to fit. Cutroom version: find repeated sections and
phrase ends in the nasheed (self-similarity of chroma / MFCC, energy dips), cut or loop at those points with short
crossfades so the total equals the sequence length, never cutting inside a sung word (Whisper word times can
check), and keep the "silent under recitation" rule.
Why: every Short with a nasheed ends abruptly or needs manual trimming today. Cutroom: missing; beat markers are
P3. Effort M. Licence own code. Confidence medium (vocal nasheeds without percussion are harder than beat music).

**R6. One-click Auto Colour.** Premiere 26.5 "Auto Color" corrects exposure and temperature per clip, group or
sequence; FCP 12.3 Match Color. Cutroom has the parts (auto white balance, Match Colour to Reference, scopes).
Add one command: auto exposure + white balance per clip, then match all clips of a camera to its best clip.
Effort S. Confidence high.

**R7. Search footage by meaning.** Premiere's Media Intelligence (on-device), Resolve IntelliSearch (objects,
words, faces), Descript Search (also through MCP), FCP transcript search, Cardboard "search by meaning". Cutroom's
plan C9 (SigLIP 2, one embedding per shot, NumPy search) matches the market. Add: expose search through the MCP
(Descript did), and leave face search off (privacy; Islamic sensitivity about images). Effort L (as planned).

**R8. Click-to-track Object Mask.** Every big editor shipped this in 2025-2026 (Premiere 26.0, Resolve Magic Mask
v2, FCP Magnetic Mask + Auto Mask). Cutroom's plan C11 is right. Use for blurring faces of attendees, posters
with pictures of living beings, phone numbers. Effort L; GPU helps.

**R9. A one-step agent setup.** Resolve 21.1 has "File > Set Up AI Assistants"; VEED OpenEdit installs as an agent
skill with one command; OpusClip and Riverside ship MCP connectors. Cutroom has the MCP server (docs/MCP.md) but no
packaged skill describing good workflows (probe -> dry run -> run -> summary). Write a Claude Code skill + a
"Connect Claude" button that writes the client config. Effort S. Licence GPL. Confidence high.

**R10. Crosstalk / audience-question separation.** Premiere's Separate Crosstalk (beta) and Resolve IntelliCut's
per-speaker tracks. For Bayans with audience Q&A it would help, but quality models need a GPU and some are
research-only. Keep it P3; first use Cutroom's speaker turns to duck the other speaker. Effort L.

### 2.3 Gap table: feature -> who has it -> Cutroom status -> how hard

| Feature | Who has it (2025-2026) | Cutroom status | How hard |
| --- | --- | --- | --- |
| Text-based editing (cut by deleting words) | Descript, Premiere, Resolve, Eddie, Riverside | Built (`t19.transcript-driven-cut`, Transcript panel) | - |
| Silence / pause removal | All; TimeBolt, AutoCut, FireCut | Built, ahead (speech map 38a76ca) | - |
| Filler words incl. unwritten "um" | Descript (English only), Gling, Captions, TimeBolt | Built (voiced-gap fillers 38a76ca) | - |
| Retake / bad take removal | Descript, Gling | Built (`t19.repeated-take-cleanup-candidates`) | - |
| Studio-quality voice cleanup | Descript, Premiere Enhance Audio, Captions, Resolve | Partly: RNNoise built; DeepFilterNet planned C14 | M |
| Auto ducking | Premiere (Dynamic Auto Ducking), Resolve | Built (ducking keys, nasheed -12 dB, silent under recitation) | - |
| Loudness to platform target | Resolve, Premiere | Built (79e5ebe) | - |
| One-click full mix | Resolve AI Audio Assistant | Partly (Even Out Speakers, Auto-match) - no single "Mix it" command | S |
| Music fitted to length | Resolve Music Editor | Missing | M |
| Beat markers / snap | Resolve, FCP | Planned P3 | S-M |
| Dialogue / music separation | Premiere Enhance Audio, Resolve | Planned P3 | M-L |
| Crosstalk separation | Premiere (beta), Resolve IntelliCut | Missing | L |
| Speaker detection | Resolve, Descript, Riverside | Built (12913b0) | - |
| Multicam follow the speaker | Resolve SmartSwitch, Premiere AI Assistant | Built (12913b0) | - |
| Script -> timeline from best takes | Resolve IntelliScript | Built (443b3c6) | - |
| Shorts finder | OpusClip, Submagic, Vizard, Riverside, CapCut, Filmora | Built (ab5be05) with Bayan fidelity rules (R17) | - |
| Virality score | OpusClip, Vizard | Deferred - do not build (R17) | - |
| Auto reframe with tracking | OpusClip, CapCut (Pro), Kapwing, Vizard | Partly: manual reframe + tracking; Reframe modes planned (6.4) | M |
| Word-by-word animated captions | Submagic, Captions, CapCut, Resolve 20, FCP 12.3 | Built (`m2.caption-word-animation`) | - |
| Automatic keyword emphasis in captions | Submagic, Captions, Descript Animate Text | Missing | S-M |
| Caption colour per speaker | OpusClip ("coming soon"), Riverside | Built (12913b0) | - |
| Urdu / Arabic transcription | Resolve (Arabic beta add-on), CapCut, Submagic (Arabic) | Built (Whisper offline) - ahead of Descript, Premiere, FCP, OpusClip | - |
| Right-to-left caption rendering | weak or absent in most | Built (`m2.graphic.bidi`) - ahead | - |
| Quran verse captions | nobody | Built (1075956) - unique | - |
| Caption translation | Premiere (27), Descript (67), Kapwing, VEED, Submagic, Vizard | Planned P3 | M |
| AI dubbing / lip sync | Descript, Captions, Opus, Filmora, VEED | Deferred - see section 4 | L + ethics |
| Text-to-speech narration | Resolve Speech Generator (English), Descript, CapCut | Missing (deferred row) | M (cloud) |
| Voice cloning / voice convert | Descript, Resolve Voice Convert | Missing - avoid for scholars | - |
| Eye contact correction | Descript, Captions, (NVIDIA Broadcast live) | Missing - avoid by default | L |
| Avatars | Descript, Captions | Missing - do not build | - |
| Object mask, click and track | Premiere 26, Resolve Magic Mask 2, FCP | Planned C11; person masks built (1125b80) | L |
| Generative remove | Premiere (beta), Runway Aleph, Filmora | Planned C12 (clean plate, LaMa for stills) | L |
| Generative extend / fill a gap | Premiere 25.2 / 26.5, Filmora AI Extend | Planned P3 "Generate extension" (step 19) | M (cloud) |
| Generated B-roll / music / SFX | Premiere 26.5, Opus Agent, Submagic | Deferred / P3; SFX from own library planned P3 | M |
| Stock B-roll suggestions | Submagic, Opus, Descript | Partly: Asset Hub; B-roll proposals planned C9 | M |
| Footage search by meaning | Premiere, Resolve IntelliSearch, Descript, Cardboard | Planned C9 | L |
| Face search | Resolve IntelliSearch | Missing - keep off (privacy) | - |
| Auto colour / match colour | Premiere Auto Color, FCP Match Color | Partly (auto WB, shot match 64db7b1) | S |
| Split a finished video at shot changes | FCP Edit Detection | Partly (adaptive scene detection 76bab06); no import command | S |
| Upscale / sharpen / deblur | Resolve SuperScale, UltraSharpen, Motion Deblur | Missing (other research topic) | M |
| Depth blur / refocus | Resolve CineFocus, Depth Map | Planned P3 (parallax / depth) | M |
| Chat / agent editing | Descript, Premiere, Kapwing, VEED, Riverside, Filmora, Captions | Built (Vidu, Auto Edit, quick commands 4b8222b, voice) | - |
| Plan preview with cost | Kapwing Kai, Adobe Plan Mode, Riverside AI Editor | Built (estimate before paid request 76a17d4); direct apply by owner's choice (P18) | - |
| Saved / reusable skills | Descript Skills | Partly (first-party skills, Learn style skill) | S-M |
| MCP for outside agents | Resolve 21.1 (Studio), Opus (Pro), Riverside, Descript; Adobe in 2027 | Built (d4e3eb7), free - ahead | S for setup polish |
| Overnight batch rough cuts | Eddie Night Shift | Built (job queue 24a7346) | - |
| XML / OTIO interchange | Opus, Eddie, AutoCut | Built (export and import 908106b) | - |
| Chapters, titles, hashtags | Gling, FireCut, Opus | Built (publishing extension a710c34) | - |
| Publishing / scheduling | Opus, Riverside, Vizard | Built (YouTube / TikTok; IG / FB manual) | - |
| Self-check of the export | none found | Built (Watch pass 959ac44) - unique | - |
| Brand layouts generated from a brand kit | Descript Generative Layouts | Partly (Brand Kit, templates) | M |

---

## 3. Where Cutroom is already ahead or on par

- **Urdu and Arabic**: offline Whisper transcription with Urdu / Arabic spelling folding, real bidi and shaping in
  captions and titles. Descript, Premiere, Final Cut and OpusClip cannot do this at all; Resolve only with a beta
  add-on on Studio.
- **Quran verse captions** from verified Tanzil text with protection of the recitation: no competitor has anything
  like it.
- **Free MCP server**: Resolve's MCP is Studio-only ($295) and needs big GPUs for its AI; Adobe's arrives in 2027;
  OpusClip's is on the $29 plan.
- **Offline, private**: competitors upload the owner's face and voice; CapCut's terms caused a storm in 2025.
- **Bayan-faithful Shorts** (R17 rules, fidelity check) instead of "virality" scores.
- **The Watch pass** (checking the exported file for frozen frames, clipped words, caption contrast) - no product
  surveyed does this.
- On par: text-based editing, pause / filler / retake cleanup (more robust than TimeBolt / Gling thanks to the
  speech map), script assembly (= IntelliScript), Follow Speakers (= SmartSwitch), per-speaker captions, overnight
  queue (= Eddie Night Shift), interchange, chapters, publishing, kinetic type, Text Behind the Subject.

---

## 4. Things to avoid, and why

- **Voice cloning, dubbing in the scholar's own voice, lip-sync and avatars** (Descript, Captions, Opus, Filmora,
  VEED). Putting words into a scholar's mouth in another language risks misrepresenting religious teaching - the
  same reason R17 puts faithfulness first. If ever wanted, only as a clearly labelled translation voice-over by
  a different, synthetic voice, with the speaker's written consent. Keep `deferred.translation-dubbing` deferred
  for the dubbing half.
- **Eye-contact correction** on a scholar reading notes: it alters the face, often looks uncanny, and the open
  models I know of depend on face models with non-commercial licences (from memory - not verified this session
  because the search budget ran out). If the owner wants it, it would be an optional download, never bundled.
- **Generated people, music and "soundscapes"**: generated music breaks the "nasheeds only" rule; generated
  images of people and especially of prophets or companions are not acceptable. Premiere 26.5's Generate Music is a
  good example of a feature that must not reach Islamic videos. If the planned "Generate extension" (step 19) is
  built, Islamic videos should block music generation and warn on generated humans.
- **Virality scores and anger / controversy hooks** (OpusClip, Vizard): against R17.
- **Face search (Resolve IntelliSearch)**: privacy risk for audience members; leave off.
- **Bundling VEED's renderer**: OpenEdit is Apache-2.0 but its renderer is PolyForm Shield (not GPL-compatible).
  Learn from its design (agent writes a composition, local render) - Cutroom's HyperFrames / Remotion bridge
  already follows it.
- **Copying Resolve's 16 GB-VRAM AI tools**: the owner's 8 GB laptop cannot run that class of model; prefer small
  CPU models and cloud options through the per-video budget.
- **Do not trust aggregator prices**: many 2026 "review" sites conflict; the prices above from official pages are
  marked as such.

---

## 5. Open questions for the owner

1. **Caption translation**: may it move from P3 into Phase C now (recommended)? Which pairs first - Urdu -> English
   only, or also Arabic speech -> Urdu? (Default: Urdu -> English, sidecar SRT plus optional two-line burned
   captions.)
2. **Translation engine**: Local (IndicTrans2 or a local LLM), Paid, or follow the video's Local / Paid / Mixed
   choice as everything else does? (Default: follow the video's mode; IndicTrans2 as the free offline option
   after a quality test on your recordings.)
3. **Glossary**: may Cutroom start with a default list of Islamic terms and honorifics (ﷺ, رضی اللہ عنہ, etc.)
   that you then edit? Should English captions write "Allah" and "the Prophet ﷺ" or "Prophet Muhammad (peace be
   upon him)"?
4. **Caption emphasis colours**: which words should never be emphasised as "hype" (for example Quran text,
   names of Allah) and which colours are acceptable for an Islamic channel?
5. **Eye contact, dubbing, avatars**: confirm they stay out (default: out).
6. **Nasheed fit-to-length**: is it acceptable to cut and loop a nasheed to fit a Short, or must nasheeds only fade
   out at a natural phrase end? (Default: cut only at phrase ends, never inside a sung word.)
7. **Claude setup button**: may Cutroom write the Claude Desktop / Claude Code MCP configuration for you when you
   click "Connect Claude"? (Default: yes, only on click, shown before writing.)
