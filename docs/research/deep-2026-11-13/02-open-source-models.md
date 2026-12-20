# Open-source models and projects for Cutroom Local (research of 13 November 2026)

Topic: open-source GitHub projects and AI models from 2025-2026 that Cutroom could use or learn from, with the focus on what runs on the owner's 8 GB, 4-core Windows laptop (CPU, or a small 4-8 GB GPU, with ONNX Runtime preferred).

How this was done: I read docs/DECISIONS.md, the 12 November plan (sections 5.2-5.4, the Phase C list and the licence traps), docs/research/REPOSITORIES.md, plan_repos.json, the capability register and the code headers of `forced_aligner.py`, `speakers.py`, `quran_match.py`, `audio_cleanup.py`, `onnx_runtime.py`, `subject_isolation.py`, `tracking.py`, `vision_models.py` and `ai_local.py`. Then I read model cards, GitHub pages, release notes and news. Nothing was downloaded, installed or run.

**Limit you should know about.** The shared web-search budget for this session ran out partway through. After that I could only open pages directly. A few facts below therefore come from my own knowledge (before June 2026) and not from a page I read today. Each one is marked "(not re-checked today)". Speeds marked "estimate" are my estimates for a 4-core laptop, not measurements.

What Cutroom already has, so this report does not report it as new:
- Whisper through FFmpeg's whisper filter (tiny to medium), with the VAD option and large-v3-turbo already planned (plan 5.2).
- A forced aligner that already uses **Meta's Omnilingual ASR CTC 300M** as sherpa-onnx exports it (int8, 365 MB), plus two Parseh wav2vec2 aligners (`forced_aligner.py`, commit 0ca3b18).
- Speaker detection without a model (MFCC voice prints), plus an optional **CAM++ embedding from sherpa-onnx's release** (`speakers.py`, commit 12913b0).
- Exact Quran verse captions: Whisper's text is matched against Tanzil's text by folding, seeds, chains and alignment (`quran_match.py`, commit 1075956).
- RNNoise voice denoise, but only with a model file the owner supplies (`audio_cleanup.py`).
- A MediaPipe person mask, vid.stab stabilisation, OpenCV tracking with YuNet faces, and ONNX Runtime used only where it was measured to be faster (`onnx_runtime.py`).
- Local AI: Qwen3 1.7B / 4B / 8B for text, and Qwen3-VL 2B / 4B for pictures, but **vision is only offered at 12 GB of memory or more** (`ai_local.py`). On the owner's 8 GB laptop there is no local vision today.
- Already planned: DeepFilterNet "Enhance speech", RIFE, BiRefNet-lite, Depth Anything V2 Small, SigLIP 2 search, SAM 2 / EdgeTAM as reference, audio-separator later.

---

## 1. Top 10 recommendations (ranked by value to this owner divided by effort)

| Rank | Item | Gap in Cutroom | Licence | Hardware | Effort | Value |
|---|---|---|---|---|---|---|
| 1 | **NVIDIA Arabic FastConformer CTC (trained on 390 h of EveryAyah Quran recitation) as a second "ear" for recitation**, through ONNX | Quran matching hears recitation only through Whisper, which is weak on tajweed recitation; uncertain matches are frequent | CC-BY-4.0 (attribution required); ONNX exports MIT | CPU; 115M parameters; int8 ONNX about 89 MB | M | Very high |
| 2 | **Upgrade the local AI catalogue to Qwen3.5 small models (0.8B / 2B / 4B)**: one file that reads text AND sees pictures and video | No local vision under 12 GB; the 8 GB laptop gets text only | Apache-2.0 | CPU / small GPU; 2B about 2.7 GB (third-party figure) | S-M | High |
| 3 | **Use the `sherpa-onnx` Python package itself** (not only its model files) as Cutroom's one audio AI runtime | Cutroom already downloads sherpa-onnx's exports but writes its own runners; each new audio model means new code | Apache-2.0; Python 3.13 Windows wheels; v2.0.1, 26 Oct 2026 | CPU | M | High |
| 4 | **Replace DeepFilterNet in the plan with GTCRN or DPDFNet** (through sherpa-onnx), and keep MossFormer2 SE 48K as the "studio" option | DeepFilterNet's last release is v0.5.6 (2023, unmaintained); RNNoise needs a model file the owner must find | GTCRN MIT; MossFormer2_SE_48K Apache-2.0; DPDFNet (licence not checked) | CPU; GTCRN is tiny (real time on any CPU); MossFormer2 about 229 MB, slow | S-M | High |
| 5 | **Urdu speech: offer whisper large-v3-turbo and an Urdu fine-tune, then measure on the owner's Bayans** | Downloads stop at medium; no Urdu-tuned model; Parakeet / Canary / Qwen3-ASR do not speak Urdu | Whisper MIT; the fine-tune's licence must be checked | CPU; turbo q5 about 550 MB (not re-checked today) | S-M | High |
| 6 | **Remove music from a clip, keep the voice** (Mel-Band RoFormer vocals model or audio-separator) | Plan row says "later"; an Islamic video cannot keep a clip with ordinary music under the speech | Code MIT; weights differ per checkpoint (Kim's Mel-Band RoFormer listed MIT; many others CC-BY-NC-SA) | CPU works but slow (estimate: slower than real time) - an overnight-queue job | M | High for this owner |
| 7 | **Tilawa (MIT) as the design reference for a phoneme-level Quran follower** | Cutroom matches words; Tilawa follows the recitation phoneme by phoneme with a "locked / ambiguous / lost" state | MIT code; its model `obadx/muaalem-model-v3_2` MIT | Browser / CPU; int8 ONNX 25 MB (lite) or 68 MB | M (ideas), L (port) | High |
| 8 | **TransNetV2 shot detection** beside PySceneDetect | Dissolves and soft cuts in documentaries are missed by histogram detection | MIT | CPU; small network, works on 48x27 frames | S-M | Medium |
| 9 | **Depth Anything 3 Small / Video Depth Anything Small** for 2.5D "parallax" stills | Plan has Depth Anything V2 Small "later"; DA3 Small is newer and also Apache | Apache-2.0 (Small only; Base / Large of Video DA are CC-BY-NC) | CPU for stills (estimate: about 1 s a picture); video depth needs a GPU | M | Medium |
| 10 | **Indic Parler-TTS for Urdu voice-over drafts** (and Piper's Arabic voice for Arabic) | Plan says "no Urdu voice" - that is no longer true | Indic Parler-TTS Apache-2.0 (Urdu officially supported); Piper engine GPL-3.0 | 0.9B: slow on CPU (estimate: several seconds per sentence); Piper real time on CPU | M | Medium (owner must decide if AI voice fits) |

Not in the top 10 but worth noting: EfficientTAM (Apache-2.0) for click-to-mask on a GPU; Real-ESRGAN's small general model for old Bayan archives; RIFE stays the right interpolation choice; Gemma 4 E2B / E4B (now Apache-2.0) as a second local model family.

---

## 2. Detailed findings

### 2.1 Speech recognition (ASR)

#### A. Quran recitation: NVIDIA Arabic FastConformer and its Quran fine-tunes (rank 1)

- **What it is.** `nvidia/stt_ar_fastconformer_hybrid_large_pcd_v1.0`: a 115M-parameter Arabic speech model with two heads (Transducer and CTC). It writes Arabic **with diacritics**. It was trained on about 1,100 hours: MASC 690 h, Common Voice 17 Arabic 65 h, FLEURS 5 h, and **TarteelAI EveryAyah 390 h (Quran recitation)**.
- **Accuracy on Quran.** On EveryAyah the card gives WER **6.55 %** (Transducer) and **7.61 %** (CTC), greedy, no language model. For comparison, its WER on ordinary Arabic (Common Voice) is 25-27 %. So this is a model that hears recitation well.
- **Licence.** CC-BY-4.0, "ready for commercial and non-commercial use". Attribution to NVIDIA is required (a line in Cutroom's About / licences page). CC-BY-4.0 is fine to download beside GPL code; I would not bundle it inside the installer, only download it with the checked-download mechanism Cutroom already uses.
- **ONNX.** NVIDIA ships only the NeMo file, but ONNX exports exist:
  - The **Khatma** model (`adnanfet/khatma-model`): the CTC head only, quantised, **about 89 MB**, runs in a browser with onnxruntime-web. Model CC BY 4.0; the ONNX export it started from is MIT (from the Tilawa project).
  - `Muno459/fastconformer-quran`: fine-tuned further on EveryAyah; WER 5.41 % overall, 0.93 % on unseen EveryAyah reciters, 8.88 % on real phone recordings. **But its licence is "NPL-1.1 (Quran-Lab No-Profit License)": commercial use and monetization not permitted.** Because the owner's YouTube channel may earn money, do not use this fine-tune. Use NVIDIA's base model.
- **Why it matters for this owner.** Cutroom's `quran_match.py` finds verses from Whisper's text. Whisper writes recitation with many errors, so many matches end "uncertain". A model trained on 390 hours of recitation, with the CTC head, gives (1) better words for the matcher, so more matches become "certain"; and (2) frame-level CTC probabilities, so once a verse is found, Cutroom can align **Tanzil's verified text itself** to the sound (the same CTC alignment the forced aligner already does with Omnilingual) and get exact word times for karaoke-style verse captions.
- **How it fits.** Run it only on the protected recitation ranges (`m5.protected-source-ranges` already finds them). The forced aligner already has the CTC-alignment code and the checked-download table (`CTC_MODELS`); this is one more entry plus an Arabic letter table. Keep Whisper for everything else.
- **Hardware.** CPU. A 115M FastConformer runs many times faster than real time on 4 cores (estimate). Memory well under 1 GB.
- **Effort.** M (2-4 days: export choice, tokenizer, a benchmark on the owner's own recitations, tests).
- **Confidence.** High on licence and training data (read on the model card today). Medium on the speed (estimate).
- **Sources.** https://huggingface.co/nvidia/stt_ar_fastconformer_hybrid_large_pcd_v1.0 ; https://huggingface.co/adnanfet/khatma-model ; https://huggingface.co/Muno459/fastconformer-quran (read 13 Nov 2026; weights upgraded June 2026, results rescored 15 Aug 2026).

#### B. Tilawa: an offline Quran follower to learn from (rank 7)

- **What it is.** https://github.com/yazinsai/tilawa (formerly "offline-tarteel"): "an offline, streaming Quran recitation engine that follows a reciter word by word and flags memorization mistakes". TypeScript core, ONNX Runtime, 350 stars, © 2026.
- **Licence.** MIT code. Its model `obadx/muaalem-model-v3_2` is MIT; the Tarteel "tlog" data and QUD benchmark are CC-BY; Tanzil gives the text - the same source Cutroom uses.
- **Models.** Two int8 ONNX files: "full" 68 MB and "lite" 25 MB.
- **What to learn.** It compares **expected and observed phonemes**, not words, and reports a state: acquiring, locked, ambiguous, lost. Each location has surah, ayah, word index and confidence. This is a cleaner model for Cutroom's "certain / uncertain" rule than word similarity, and phonemes are the right unit for recitation (elongation, idgham and other tajweed changes break word matching).
- **Use in Cutroom.** First as a design reference for the next version of `quran_match.py` ("locked" maps to certain, "ambiguous" maps to uncertain, as with Ar-Rahman 55:13). Later, possibly its lite model as a third check. The code is TypeScript, so porting is the work.
- **Effort.** M to adopt the ideas, L to port the engine. **Confidence:** medium (page read; the matching algorithm is not described in the README).

#### C. Urdu Bayans: which model (rank 5)

What I found:
- **No 2026 head-to-head Urdu benchmark exists** that covers Whisper, Omnilingual ASR and Qwen3-ASR together. The best independent study is "WER We Stand: Benchmarking Urdu ASR Models" (COLING 2025): Seamless-large was best on read speech, **Whisper-large was best on conversational speech**; MMS-1B was behind even mid-sized Whisper. A Bayan is closer to conversational speech. https://aclanthology.org/2025.coling-main.397/
- **Urdu fine-tunes of Whisper.** `kingabzpro/whisper-large-v3-turbo-urdu`: WER 26.2 % on Common Voice 17 Urdu; the large-v3 version 26.0 %, so turbo loses nothing after fine-tuning. A LoRA turbo fine-tune (`awaaz-se-alfaaz`) reports **37.2 % zero-shot turbo, down to 25.8 % after fine-tuning** on Common Voice 23. That is roughly a third fewer errors. I did not read the licences of these fine-tunes - check before use.
- **Models that do NOT help Urdu:** NVIDIA Parakeet TDT 0.6B v3 (25 European languages only; CC-BY-4.0) and Canary; Qwen3-ASR 1.7B (Apache-2.0, 30 languages, **Arabic yes, Urdu no**, GPU-oriented, Jan 2026); Moonshine (MIT; speech-to-text in 10 languages including Arabic, not Urdu).
- **whisper.cpp itself:** v1.9.0 (June 2026) added NVIDIA Parakeet support; v1.9.2 improved VAD timestamps; latest v1.9.5 (6 Oct 2026). Parakeet in whisper.cpp is useful for English talks only.
- **Omnilingual ASR CTC 300M:** Cutroom already uses it for alignment. For transcription of Urdu I found no published Urdu WER; a Pashto study gives about 33-40 % WER for the 300M CTC model, which suggests it is not better than Whisper for transcription.

Recommendation:
1. Add **large-v3-turbo** (quantised) to the Whisper downloads now - the plan already names it (5.2). On 4 cores expect roughly real time or slower (estimate); fine for the overnight queue, too slow for a quick preview.
2. Convert the best-licensed **Urdu fine-tune of turbo** to ggml (whisper.cpp ships the conversion script) and offer it as "Urdu (fine-tuned)".
3. **Measure on the owner's own Bayans**, not on Common Voice: 10 minutes of three different Bayans, corrected once by hand, as a golden test. Pick the default by measured WER and speed. Cutroom's `text_fold.py` already makes Urdu spelling variants compare as one, which keeps the WER fair.
- **Effort** S (turbo) + M (fine-tune and the benchmark). **Confidence** medium: the numbers are from model cards, not independent tests.
- **Sources.** https://huggingface.co/kingabzpro/whisper-large-v3-turbo-urdu ; https://friendli.ai/models/awaaz-se-alfaaz/whisper-turbo-v3-urdu ; https://huggingface.co/Qwen/Qwen3-ASR-1.7B ; https://huggingface.co/nvidia/parakeet-tdt-0.6b-v3 ; https://github.com/moonshine-ai/moonshine ; https://github.com/ggml-org/whisper.cpp/releases ; https://newreleases.io/project/github/ggml-org/whisper.cpp/release/v1.9.2 ; https://arxiv.org/pdf/2605.26978 (Pashto, 2026).

#### D. WhisperX, faster-whisper / CTranslate2, Distil-Whisper

- **WhisperX** (BSD-2 code) - already in the plan as an idea source; its alignment step is what Cutroom's forced aligner already does with ONNX. Nothing new to adopt. It pulls in torch and pyannote, which Cutroom avoids.
- **faster-whisper / CTranslate2** (MIT) - faster than whisper.cpp on some CPUs, but it is a second Whisper engine with its own model format. Cutroom's choice of whisper.cpp inside FFmpeg means one engine and no Python ML stack. **Keep whisper.cpp.** Shotcut made the same choice (whisper.cpp 1.8.3 with Vulkan GPU on Windows in 26.4, April 2026).
- **Distil-Whisper** - English only (and a few European languages); no use for Urdu or Arabic. (not re-checked today)

### 2.2 Speaker detection (diarization)

- **pyannote community-1** (pyannote.audio 4.0, Sept 2025): weights CC-BY-4.0, but the download is gated (contact details on Hugging Face), and pyannote.audio needs torch and has telemetry on by default (the plan already says "never pyannote itself"). https://huggingface.co/pyannote/speaker-diarization-community-1
- **sherpa-onnx's diarization** uses `pyannote/segmentation-3.0` converted to ONNX (5.7 MB, int8 1.5 MB) plus an embedding model (3D-Speaker or NeMo TitaNet small). Cutroom already uses the CAM++ embedding from the same release. The missing piece is the **segmentation model**, which finds overlapping speech and exact turn edges far better than MFCC frames. The `reverb-diarization-v1` segmentation model in the same list is **non-commercial - avoid**. https://k2-fsa.github.io/sherpa/onnx/speaker-diarization/models.html
- **NVIDIA Streaming Sortformer 4spk v2**: one of the best in an independent benchmark (DER 13.24 % on DIHARD III with up to 4 speakers); a 2026 guide lists v2 as CC-BY-4.0 (v1 was CC-BY-NC). I could not confirm on NVIDIA's page and found no ONNX export in sherpa-onnx. Watch it; do not build on it yet. https://kili-technology.com/blog/speaker-diarization-models-guide-benchmarks-and-failure-modes-2026 ; https://arxiv.org/html/2509.26177v1
- **DiariZen**: code MIT, **weights CC-BY-NC-4.0**, and the slowest system tested (about 20x slower). Avoid.
- **Use in Cutroom.** Add pyannote segmentation-3.0 (ONNX, 1.5 MB int8) as the optional "better turns" step in `speakers.py`. For a Bayan with a host and a scholar, or a Q&A session, this fixes turn edges and overlaps. Effort S-M. Confidence on the segmentation model's licence: **medium**. sherpa-onnx's page says a LICENSE file is included but does not name it; pyannote/segmentation-3.0 is MIT on its own card (not re-checked today).

### 2.3 sherpa-onnx as one runtime (rank 3)

- **What it is.** https://github.com/k2-fsa/sherpa-onnx - Apache-2.0, about 15.9k stars. One library for speech recognition (Whisper, NeMo CTC / Transducer, Omnilingual, Moonshine, Zipformer), VAD, speaker diarization and identification, speech enhancement (GTCRN, DPDFNet), source separation, TTS (Piper / VITS, Kokoro, Matcha and others), punctuation, language identification and audio tagging, all on ONNX Runtime.
- **Windows and Python 3.13.** PyPI `sherpa-onnx` **2.0.1, released 26 October 2026**, has CPython 3.13 wheels for win_amd64 (2.2 MB). https://pypi.org/project/sherpa-onnx/
- **Why it matters.** Cutroom already chose sherpa-onnx's model exports twice (Omnilingual aligner, CAM++ speakers). Using the package would give the NVIDIA Arabic CTC model (rank 1), the diarization segmentation (2.2), GTCRN / DPDFNet (rank 4) and Piper Arabic (rank 10) with almost no new inference code. Each stays optional, downloaded and checked by SHA-256 as today.
- **Caution.** Measure memory and start time with `onnx_runtime.py`'s method first (owner's decision R19, "subject to benchmarking"). Keep Cutroom's own CTC aligner if it is already as good.
- **Effort** M. **Confidence** high (pages read today).

### 2.4 Voice cleaning and music removal

#### A. Enhance speech: DeepFilterNet is stale; use GTCRN / DPDFNet / MossFormer2 (rank 4)

- **DeepFilterNet** (MIT / Apache-2.0): the GitHub releases page shows **v0.5.6 as the latest**; that release is from 2023 (not re-checked today for the year, the page hides it). A community "DeepFilterNet Plus" fork exists (LinuxLinks, Nov 2026) and a successor research model **DPDFNet** (arXiv 2512.16420, revised Jan 2026) extends DeepFilterNet2 and is **already packaged in sherpa-onnx** at 8, 16 and 48 kHz. The plan's "Enhance speech (DeepFilterNet)" should be retargeted.
- **GTCRN**: MIT; a very small network (tens of thousands of parameters); in sherpa-onnx since March 2025 as `gtcrn_simple`. 16 kHz, so it is a "clean the voice" tool, not a "studio" tool; real time on any CPU. Good as the free default that needs no model hunting (RNNoise today needs a file the owner must find).
- **MossFormer2_SE_48K** (Alibaba ClearerVoice-Studio): **Apache-2.0 weights**, 48 kHz, a third-party ONNX export of about 229 MB. Higher quality, slower; good as "Studio voice" render-and-replace in the overnight queue. https://huggingface.co/alibabasglab/MossFormer2_SE_48K ; https://huggingface.co/TigreGotico/audiosronnx-mossformer2
- **Resemble Enhance** (MIT) and **VoiceFixer** (MIT): both need torch, and Resemble Enhance is GPU-heavy; skip (not re-checked today).
- **Why it matters.** Bayans are often recorded in mosques with fans, echo and crowd noise. A one-click clean voice is one of the most used features for this kind of channel.
- **Effort** S (GTCRN through sherpa-onnx) to M (MossFormer2 render-and-replace). **Confidence** high on licences, medium on quality (not listened to).

#### B. Remove music, keep the voice (rank 6)

- **Why it matters here, more than elsewhere.** The owner's rule: no ordinary music in Islamic videos (R15, Q14). Old recordings or clips from events sometimes have music under the speech. Today the only choice is not to use the clip. A vocals-only stem lets the owner keep the speech.
- **Options.**
  - `python-audio-separator` (already in plan_repos as REFERENCE): MIT code; wraps Demucs, MDX-Net and RoFormer models.
  - **Mel-Band RoFormer vocals** (Kimberley Jensen's checkpoint): listed as **MIT**, per its repository; training data not stated. Many other RoFormer checkpoints are **CC-BY-NC-SA-4.0** - avoid those. https://huggingface.co/Ryan5453/unblend ; https://arxiv.org/html/2409.04702v1
  - **HT-Demucs**: code MIT, but "no explicit license grant for the released HTDemucs weights has been identified" (Unblend's notes). The original repository was archived (not re-checked today). Treat the weights as unclear.
  - sherpa-onnx also has a source-separation function (models not checked today).
- **Hardware.** RoFormer models are large; on a 4-core CPU expect slower than real time (estimate: a 30-minute Bayan could take an hour or more). That is acceptable as an overnight-queue job; with a 4-8 GB GPU it is fast.
- **Islamic check.** The separated voice must be checked by ear (separation leaves faint music "bleed"). Cutroom's speech map already says where music is held; the same detector can warn when bleed is still audible.
- **Effort** M. **Confidence** medium (licences vary per checkpoint; check the exact file).

### 2.5 Segmentation, matting and cut-outs

- **SAM 3** (Meta, 19 Nov 2025): text prompts ("the man in white"), image and video. Licence is Meta's own **SAM License**: royalty-free, commercial use allowed, but with use restrictions (military, ITAR, sanctioned parties) and terms Meta can change. Extra restrictions mean it **cannot be combined into GPL code**; it can only be an optional download the owner accepts. Heavy (needs a GPU for video). https://roboflow.com/model-licenses/segment-anything-3 ; https://huggingface.co/facebook/sam3/blob/main/LICENSE
- **EfficientTAM** (Apache-2.0, code and checkpoints; 843 stars; last news Jan 2025): SAM 2-style video masks, ">10 frames per second on iPhone 15"; no CPU figures, no ONNX in the repo. With a 4-8 GB GPU it is the realistic "click an object, follow it" model. On CPU, the plan's approach (segment keyframes, track between) stays right. https://github.com/yformer/EfficientTAM
- **EdgeTAM** (Meta, Apache-2.0) - already in plan_repos; same role. (not re-checked today)
- **Kdenlive's lesson.** Kdenlive 25.04 (April 2025) added SAM2 object masks; 25.08 reduced its memory use and added a CUDA installer. Users still report "ModuleNotFoundError: No module named 'torch'" (25.08.3). Lesson: **do not ship a torch-in-a-venv installer**; ONNX files with checked downloads, as Cutroom does, are the better path. https://kdenlive.org/news/releases/25.08.0 ; https://discuss.kde.org/t/kdenlive-25-08-3-modulenotfounderror-no-module-named-torch/43573
- **MatAnyone 2** (CVPR 2026): very good hair-level video matting, but **NTU S-Lab License 1.0, non-commercial**. Avoid. https://pq-yang.github.io/projects/MatAnyone2
- **RobustVideoMatting** (GPL-3.0, code and weights; not re-checked today): human matting with memory between frames, MobileNetV3 version is light. Because Cutroom is GPL-3.0-or-later, RVM is **licence-compatible** (the plan's note "GPL code: ideas only" was written when a closed version was possible). It could be a better second person-matting option than the MediaPipe selfie model on 16:9 talks (temporal stability, hair). It is from 2021 and unmaintained; ONNX exports exist in its repo. Effort M; worth a measured comparison against the current mask.
- **BiRefNet-lite** (MIT, 44M parameters, community ONNX export MIT): already planned for the Asset Hub. One data point: the larger Swin-T BiRefNet took about 4.7 s per picture on an M1 Max CPU; lite is faster. Fine for stills, not for video. Watch out for derivatives such as "CrispCut" (AGPL). https://huggingface.co/onnx-community/BiRefNet_lite-ONNX
- **rembg** (MIT): a wrapper; its model choice matters (BRIA RMBG 2.0 is non-commercial - already in the plan's traps).

### 2.6 Depth (rank 9)

- **Depth Anything 3 Small**: **Apache-2.0** on the official card (`depth-anything/da3-small`); LiteRT and ONNX conversions exist. Newer than V2 (which the plan has). https://huggingface.co/depth-anything/da3-small
- **Video Depth Anything Small**: Apache-2.0 (Base / Large CC-BY-NC); ONNX conversion exists. Video depth that does not flicker, but too slow for long clips on CPU.
- **Distill-Any-Depth** Small / Base: listed MIT by uploaders; upstream not confirmed.
- **Use in Cutroom.** Documentaries use many still photos (mosques, manuscripts, landscapes). A depth map turns a still into a slow 2.5D parallax move - a strong "documentary look" that is still respectful (no generated people). Also "Text Behind the Subject" for stills without a person, and depth blur. Effort M. Confidence high on licences.

### 2.7 Frame interpolation (slow motion)

- **RIFE** (MIT) stays the right choice and is already planned. Practical-RIFE has v4.25 / v4.26 weights (a third-party mirror lists v4.26; repo last update about Nov 2025, per an aggregator). Official ONNX exports stop at older versions (vs-mlrt lists v4.2-v4.10); newer ones need a manual export. **rife-ncnn-vulkan** (MIT, in plan_repos) runs on any Vulkan GPU including Intel and AMD integrated graphics - the best option for a laptop. https://github.com/AmusementClub/vs-mlrt/releases
- **FILM** (Google, Apache-2.0): good for large motion between photos; heavier; TensorFlow. (not re-checked today)
- **GIMM-VFI**: 408 stars; needs about **8 GB of GPU memory for 2K** at 8x; licence not named on the page. Avoid for this laptop. https://github.com/GSeanCDAT/GIMM-VFI
- **Islamic rule.** Never on recitation ranges; the recitation is never sped up or slowed (already enforced for speed changes - make sure the same guard covers AI slow motion).

### 2.8 Upscaling and restoration

- **Real-ESRGAN** (BSD-3; not re-checked today): its small `realesr-general-x4v3` model is the practical one. The ncnn-vulkan build's last release is v0.2.0 (April 2022) but it still works and runs on integrated GPUs. On CPU, 720p to 1440p takes seconds per frame (estimate), so a 30-minute video is an overnight job or longer.
- **SwinIR** (Apache-2.0): better quality, much slower; skip for video.
- **SeedVR2** (Apache-2.0, diffusion): needs a big GPU and **can invent new faces and drift between frames**. Avoid for religious talks, where the speaker's real face matters.
- **Video2X** (a front end; I believe AGPL-3.0, not re-checked today): ideas only.
- **Use in Cutroom.** Narrow but real: old low-resolution Bayan recordings (240p / 360p archives) put into a 1080p project. Offer "Upscale old footage" as a render-and-replace job like Stabilize, with a clear time estimate before it starts. Effort M. Value medium-low for this owner (most footage is modern).
- **Deflicker**: FFmpeg's `deflicker` filter already covers simple flicker; AI deflicker models (e.g. "All-in-one deflicker") need a GPU and have research licences (not re-checked today). Skip.
- **Stabilisation**: Cutroom has vid.stab; Gyroflow (GPL-3.0) needs phone gyro data - only useful if the owner films on a phone that records it. Skip for now.

### 2.9 Tracking

- **ByteTrack** (MIT; not re-checked today): links face boxes across frames with IDs. Cheap (no network; just boxes from YuNet). Useful for Reframe with two people on screen (host and scholar) and for "Follow Speakers" (commit 12913b0): keep a stable ID per face, then tie face IDs to speaker IDs. Effort S-M. Good value for podcasts / Q&A.
- **CoTracker 3** (Meta, Oct 2024): "the majority licensed under CC-BY-NC", and "a GPU is strongly recommended". Avoid. https://github.com/facebookresearch/co-tracker
- OpenCV Zoo's ViTTrack is already in the plan.

### 2.10 Shot and highlight detection

- **TransNetV2** (MIT): a small network that reads 100-frame windows at 48x27 pixels, so it is fast on CPU; ONNX packages (`shot-detection` on PyPI) and a PyTorch port (`transnetv2-pytorch` 1.0.3, 2025) exist. It catches dissolves and fades that histogram methods miss. Use it in the planner and Style DNA learning for documentaries; keep PySceneDetect as the no-model fallback. Effort S-M (rank 8). https://pypi.org/project/transnetv2-pytorch/ ; https://pypi.org/project/shot-detection/
- **AutoShot**: licence not found; skip.
- **Lighthouse** (LINE, Apache-2.0 code, 273 stars, v1.2 Nov 2025): one library for Moment-DETR, QD-DETR, CG-DETR, R2-Tuning and others, CPU inference with CLIP features, and audio moment retrieval. **But: maximum video length 150 seconds**, and the QVHighlights training data is non-commercial (not re-checked today). Cutroom's transcript-based "Find Shorts" (commit ab5be05) is the better approach for talks. Use Lighthouse only as a reading list. https://github.com/line/lighthouse

### 2.11 Small vision-language models (rank 2)

- **Qwen3.5 small** (0.8B, 2B, 4B, 9B; Apache-2.0; released about 2 March 2026): text, **image and video input** in one model; 262k context; "201 languages"; thinking mode off by default (the 2B card warns it can loop in thinking mode - keep it off). Qwen3.5-2B's own card gives VideoMME 69.0 without subtitles. llama.cpp supports Qwen3.5 text and vision; community GGUFs exist (Unsloth). Sizes about 1.0 GB (0.8B), 2.7 GB (2B), 3.4 GB (4B) (third-party figures). https://huggingface.co/Qwen/Qwen3.5-2B ; https://artificialanalysis.ai/articles/qwen3-5-small-models
- **Gemma 4 E2B / E4B** (Google, 2 April 2026): **now Apache-2.0** (Gemma 3 had Google's own terms, which is why `ai_local.py` excludes Gemma). E2B / E4B also take **audio** (speech recognition and speech translation). Worth a test as a second family, especially for describing B-roll and checking a cut. https://ai.google.dev/gemma/docs/core/model_card_4
- **Florence-2** (Microsoft, MIT, 230M / 770M): not a chat model; captions, object boxes and OCR fast on CPU; ONNX versions exist (not re-checked today). Good for "what is in this shot" tags at scale for the semantic index.
- **SmolVLM2** (Hugging Face, Apache-2.0, 256M / 500M / 2.2B, Feb 2025): video-capable and tiny; weaker than Qwen3.5.
- **InternVL3.5** 2B: Apache-2.0 per its card; 1B not confirmed.
- **LFM2-VL / LFM2.5-VL** (Liquid AI): "LFM Open License" with a USD 10M revenue limit - not open source in the GPL sense. Avoid.
- **Use in Cutroom.** Today an 8 GB laptop gets no local vision (`ai_local.py`: Qwen3-VL 2B from 12 GB). A single Qwen3.5-2B (4-bit, about 1.5-2 GB, estimate) could be both the text planner and the vision checker on the 8 GB tier - one model loaded, not two. Steps: add catalogue entries with SHA-256 pins; measure plan quality against Qwen3 1.7B on the existing Auto Edit goldens; measure memory with Cutroom open. Effort S-M. Confidence high on licence and features, medium on the memory estimate.

### 2.12 Embeddings for search

- **SigLIP 2** (Apache-2.0) is already the plan's choice for the semantic index - still right.
- **MobileCLIP2** (Apple): weights under "apple-amlr", read by others as research-only. Avoid.
- **jina-clip-v2**: CC-BY-NC (not re-checked today). Avoid.
- **For transcripts (Urdu / Arabic / English meaning search):** multilingual-e5-small (MIT, about 118M) or BGE-M3 (MIT, 568M) - both cover Urdu through XLM-R (not re-checked today); **EmbeddingGemma 300M** is under the Gemma licence (not open source) - avoid. Use case: "find where he talks about patience" across all Bayans, even when the word "sabr" is not said. Effort M. Confidence medium.

### 2.13 Text-to-speech for Urdu / Arabic voice-over (rank 10)

- **Indic Parler-TTS** (AI4Bharat): **Apache-2.0**, 0.9B, **Urdu officially supported** (no named Urdu speakers; the voice is described with a text prompt). An ONNX port exists (`OpenVoiceOS/phoonnx-indic-parler`). Slow on CPU (estimate), fine for short narration lines. https://huggingface.co/ai4bharat/indic-parler-tts
- **Piper** (now `OHF-Voice/piper1-gpl`, GPL-3.0, 6.3k stars): voices for **Arabic (ar)**, Hindi and Farsi; no Urdu folder seen. Real time on CPU. GPL-3.0 is compatible with Cutroom now. Each voice has its own licence (docs/LICENSING.md). https://github.com/OHF-Voice/piper1-gpl
- **Moonshine** (MIT) now also has TTS in 16 languages including **Arabic and Hindi** (not Urdu). https://github.com/moonshine-ai/moonshine
- **Kokoro-82M** (Apache-2.0): English, Spanish, French, Hindi, Italian, Japanese, Portuguese, Mandarin - no Urdu or Arabic (not re-checked today).
- **Chatterbox Multilingual** (MIT, 23 languages incl. Arabic and Hindi, no Urdu): **retired in August 2026**, no updates; every file carries Resemble's hidden "Perth" watermark. Avoid. https://github.com/resemble-ai/chatterbox
- **XTTS-v2** (Coqui Public Model License, non-commercial), **F5-TTS** (weights CC-BY-NC), **Meta MMS-TTS Urdu** (CC-BY-NC), **Fish / OpenAudio** (CC-BY-NC-SA): avoid.
- **Islamic and ethical rules (please confirm):** never synthesise Quran recitation; never clone a scholar's voice; label synthetic narration in the project's record. Good uses: a draft narration for a documentary before the owner records his own voice; a "scratch voice" so timing can be edited first.

### 2.14 Open-source editors to learn from

| Editor | State (2025-2026) | What to learn |
|---|---|---|
| **Kdenlive** (GPL) | 25.04 (Apr 2025) SAM2 object masks; OTIO import / export rewritten in C++; waveforms about 3x faster; 26.04 adds animated transition previews, automatic transition length, multi-clip speed change, zoom-to-mouse; dopesheet planned; Microsoft Store "soon". | Auto transition length on drop; a dopesheet across effects; avoid its torch install problems. https://planet.kde.org/kdenlive-2026-04-18-state-of-kdenlive-2026/ |
| **Shotcut / MLT** (GPL / LGPL) | 26.4 (30 Apr 2026): whisper.cpp 1.8.3 with **Vulkan GPU** speech-to-text on Windows, a "Use GPU" checkbox; 25.10 added local AI features. | A Vulkan build of whisper.cpp would let any laptop GPU (Intel / AMD too) speed up Cutroom's transcription; check whether Cutroom's FFmpeg build can use it. https://phoronix.com/news/shotcut-26.4-released |
| **OpenShot** (GPL) | 3.4 (15 Dec 2025): about 32 % faster, lower memory, LUT, sharpen, outline effects, experimental timeline. No AI. | Little new. https://www.openshot.org/blog/2025/12/15/new_openshot_release_340/ |
| **Blender VSE** | 5.0 (Nov 2025): compositor strip modifier, HDR scopes, strip properties moved, a scene per sequencer, storyboarding template. | HDR scopes design. https://www.cgchannel.com/2025/11/blender-5-0-is-out-check-out-its-5-key-features |
| **Olive** (GPL) | Still "early alpha, highly unstable" in 2026. | Nothing to adopt. |
| **auto-editor** (public domain) | Now written in **Nim** (5.9k stars); cut by loudness or motion, labels with per-label actions (cut / keep / speed up), exports to Premiere, Resolve, FCP, Shotcut, Kdenlive, EDL. | Already used for ideas and import (commits 908106b, 49a0186). |
| **Remotion / Motion Canvas / Revideo** | Already covered in the plan (track E). Remotion not open source; Motion Canvas MIT; Revideo MIT (activity slowed, not re-checked today). | No change. |

---

## 3. Where Cutroom is already ahead or on par

- **Model delivery.** Checked downloads with pinned SHA-256 and sizes, ONNX first, no torch. Kdenlive's SAM2 / Whisper still breaks on "No module named torch" in 25.08.3; Cutroom's path avoids that whole class of failure.
- **Whisper inside FFmpeg** - the same engine Shotcut uses (whisper.cpp), without a second process.
- **Forced alignment with Omnilingual CTC through ONNX** - the same idea as WhisperX, without torch, and with an Apache-2.0 model (WhisperX's default MMS aligner is non-commercial).
- **Speaker detection that works with no model at all**, then improves with CAM++. Most editors need pyannote and a GPU.
- **Quran verse captions from Tanzil's text only, never invented, with "certain / uncertain"** - no other open editor has this. Tilawa-style phonemes and the NVIDIA Arabic CTC model would make it stronger, not replace it.
- **ONNX Runtime used only where measured faster** - a stricter rule than any editor studied.
- **Transcript-based Shorts finding** - better for talks than video-only highlight models (Lighthouse's 150-second limit).

## 4. Things to avoid, and why

| Avoid | Why |
|---|---|
| `Muno459/fastconformer-quran` and other "No-Profit" Quran fine-tunes | NPL licence: no monetization; the owner's channels may earn money. Use NVIDIA's CC-BY-4.0 base. |
| DiariZen weights, reverb-diarization-v1 | Non-commercial; DiariZen also about 20x slower. |
| CoTracker 3, MatAnyone / MatAnyone 2, jina-clip-v2, MobileCLIP2 | Non-commercial or research-only weights; CoTracker needs a GPU. |
| XTTS-v2, F5-TTS weights, MMS-TTS, Fish / OpenAudio | Non-commercial voices. |
| Chatterbox | Retired August 2026; hidden watermark; no Urdu. |
| SAM 3 bundled in the installer | SAM License adds use restrictions and can change; only as an optional download with the owner's acceptance. |
| GIMM-VFI, SeedVR2, Video Depth Anything Base / Large | Need 8 GB+ of GPU memory, or non-commercial; diffusion upscalers can change faces. |
| pyannote.audio itself, Kdenlive-style torch installers | torch on an 8 GB laptop, telemetry by default, fragile installs. |
| LFM2-VL / LFM2.5-VL, EmbeddingGemma | Not open source (revenue cap / Gemma terms). |
| Qwen3-ASR, Parakeet, Canary, Distil-Whisper for Urdu | No Urdu. (Qwen3-ASR has Arabic, but is GPU-oriented.) |
| DeepFilterNet as a new dependency | Unmaintained since 2023; DPDFNet / GTCRN cover the same need through sherpa-onnx. |
| Any AI frame interpolation, speed change or voice cleaning on protected recitation | Owner's rule: the recitation is never cut or sped up; voice cleaning on recitation only if the owner approves. |
| Third-party "MIT" claims that conflict with the official card | Seen for MatAnyone 2 and MobileCLIP2 ONNX; always use the official card's licence. |

## 5. Open questions for the owner

1. **GPU.** Does the laptop have a graphics card, and which (NVIDIA, Intel, AMD; how much memory)? The answer decides whether SAM-style masks, RoFormer music removal and RIFE run in minutes or overnight. (Default: plan for CPU, offer the GPU path when found.)
2. **NVIDIA Arabic model.** It needs an attribution line ("contains a model by NVIDIA, CC-BY-4.0"). Is that acceptable? (Default: yes, in the licences page.)
3. **Recitation styles.** Are the recitations in your videos all Hafs 'an 'Asim? The Quran models are trained on Hafs. (Default: Hafs; other riwayat stay "uncertain".)
4. **Removing music from old clips.** If a clip has music under a Bayan, may Cutroom offer "keep only the voice" (with a warning that faint music may remain)? (Default: offer it, unticked, with a listen-first check.)
5. **AI voice.** Do you want an AI Urdu / Arabic voice for documentary narration at all? (Default: off; if on, never for Quran, never a real person's voice, always marked as synthetic.)
6. **Your test set.** May I use 10 minutes from three of your own Bayans (kept on your PC only) as the Urdu accuracy test to choose the default Whisper model? (Default: ask before using any file.)
7. **Old footage.** Do you have old low-resolution Bayan recordings you want upscaled? (Default: low priority.)

---

## Sources (read 13 November 2026 unless noted)

- NVIDIA Arabic FastConformer: https://huggingface.co/nvidia/stt_ar_fastconformer_hybrid_large_pcd_v1.0
- Khatma ONNX: https://huggingface.co/adnanfet/khatma-model
- FastConformer-Quran (NPL): https://huggingface.co/Muno459/fastconformer-quran
- Tilawa: https://github.com/yazinsai/tilawa
- Urdu ASR benchmark (COLING 2025): https://aclanthology.org/2025.coling-main.397/
- Urdu Whisper fine-tunes: https://huggingface.co/kingabzpro/whisper-large-v3-turbo-urdu ; https://friendli.ai/models/awaaz-se-alfaaz/whisper-turbo-v3-urdu
- Qwen3-ASR: https://huggingface.co/Qwen/Qwen3-ASR-1.7B
- Parakeet TDT 0.6B v3: https://huggingface.co/nvidia/parakeet-tdt-0.6b-v3
- Moonshine: https://github.com/moonshine-ai/moonshine
- whisper.cpp releases: https://github.com/ggml-org/whisper.cpp/releases ; https://newreleases.io/project/github/ggml-org/whisper.cpp/release/v1.9.2
- Omnilingual in sherpa-onnx: https://csukuangfj.github.io/sherpa/onnx/omnilingual-asr/models.html ; Pashto study https://arxiv.org/pdf/2605.26978
- sherpa-onnx: https://github.com/k2-fsa/sherpa-onnx ; https://pypi.org/project/sherpa-onnx/ ; https://k2-fsa.github.io/sherpa/onnx/speaker-diarization/models.html ; https://k2-fsa.github.io/sherpa/onnx/speech-enhancement/index.html
- pyannote community-1: https://huggingface.co/pyannote/speaker-diarization-community-1
- Diarization benchmarks: https://arxiv.org/html/2509.26177v1 ; https://kili-technology.com/blog/speaker-diarization-models-guide-benchmarks-and-failure-modes-2026
- DiariZen licence: https://hug-proxy.pages.dev/BUT-FIT/diarizen-wavlm-large-s80-md (mirror of the BUT-FIT card)
- DeepFilterNet releases: https://github.com/Rikorose/DeepFilterNet/releases ; DPDFNet https://arxiv.org/abs/2512.16420v2
- GTCRN: https://github.com/biglinux/gtcrn (mirror) ; MossFormer2: https://huggingface.co/alibabasglab/MossFormer2_SE_48K ; https://huggingface.co/TigreGotico/audiosronnx-mossformer2
- RoFormer / Demucs weights: https://huggingface.co/Ryan5453/unblend ; https://arxiv.org/html/2409.04702v1
- SAM 3 licence: https://roboflow.com/model-licenses/segment-anything-3 ; https://huggingface.co/facebook/sam3/blob/main/LICENSE
- EfficientTAM: https://github.com/yformer/EfficientTAM ; CoTracker: https://github.com/facebookresearch/co-tracker
- MatAnyone 2: https://pq-yang.github.io/projects/MatAnyone2 ; https://arxiv.org/html/2512.11782v2
- BiRefNet-lite ONNX: https://huggingface.co/onnx-community/BiRefNet_lite-ONNX ; CPU anecdote https://dev.to/kiarina/removing-a-portrait-background-with-birefnet-onnx-on-cpu-gbj
- Depth: https://huggingface.co/depth-anything/da3-small ; https://huggingface.co/AEmotionStudio/Video-Depth-Anything-Small
- RIFE: https://github.com/AmusementClub/vs-mlrt/releases ; https://huggingface.co/anon0077/RIFE-Models ; GIMM-VFI https://github.com/GSeanCDAT/GIMM-VFI
- Upscaling overview: https://www.forasoft.com/learn/ai-for-video-engineering/articles-ai/real-esrgan-basicvsr-ott-archive-upscaling (27 May 2026)
- TransNetV2: https://pypi.org/project/transnetv2-pytorch/ ; https://pypi.org/project/shot-detection/ ; Lighthouse https://github.com/line/lighthouse
- Qwen3.5: https://huggingface.co/Qwen/Qwen3.5-2B ; https://artificialanalysis.ai/articles/qwen3-5-small-models (5 Mar 2026)
- Gemma 4: https://ai.google.dev/gemma/docs/core/model_card_4 ; https://www.eweek.com/news/google-gemma-4-apache-2-open-models/
- Small VLM survey: https://tinyweights.dev/posts/best-local-vision-language-models-2026/ ; LFM2-VL https://www.liquid.ai/blog/lfm2-vl-efficient-vision-language-models
- MobileCLIP2 licence: https://huggingface.co/apple/MobileCLIP2-B/blob/main/README.md ; EmbeddingGemma https://huggingface.co/google/embeddinggemma-300m
- TTS: https://huggingface.co/ai4bharat/indic-parler-tts ; https://huggingface.co/OpenVoiceOS/phoonnx-indic-parler ; https://github.com/OHF-Voice/piper1-gpl ; https://huggingface.co/rhasspy/piper-voices ; https://github.com/resemble-ai/chatterbox ; https://github.com/ahmedHanzala/urdu-tts
- Editors: https://planet.kde.org/kdenlive-2026-04-18-state-of-kdenlive-2026/ ; https://kdenlive.org/news/releases/25.08.0 ; https://discuss.kde.org/t/kdenlive-25-08-3-modulenotfounderror-no-module-named-torch/43573 ; https://phoronix.com/news/shotcut-26.4-released ; https://www.openshot.org/blog/2025/12/15/new_openshot_release_340/ ; https://www.cgchannel.com/2025/11/blender-5-0-is-out-check-out-its-5-key-features ; https://github.com/WyattBlue/auto-editor
