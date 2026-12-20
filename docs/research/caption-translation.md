# Caption translation and key-word emphasis (Phase E wave 2 batch I, 13 November 2026)

Research: docs/research/deep-2026-11-13/README.md ranks 8 and 9; report 01 sections R1 and R2; report 02.
Code: caption_translate.py (captions.translate), caption_emphasis.py (captions.emphasise), the glossary
resources/glossary/islamic_terms.json, the Captions panel's "Translate..." and "Emphasise key words".

## What is never machine-translated

- Quran verse captions (the "Quran Verses" track): the Kanzul Iman line beside them (the Quran Translation track),
  or the owner's Kanzul Iman file's line; without either the verse stays in Arabic with a note. Verse text is never
  sent to any engine (docs/DECISIONS.md R06, Q7, X3, X4).
- Captions over a protected part of the recording (recitation, quotations): kept as they are.
- Arabic quotations inside an Urdu caption (words with Arabic-only letters or harakat, two or more in a row) and the
  honorifics (rules_engine.HONORIFICS plus the glossary's): they become placeholders (⟦1⟧) before the engine sees
  the caption and come back unchanged after it.
- Glossary terms with a spelling for the target language (salah, zakat, Insha'Allah, Rasulullah): written in that
  spelling. Names of Allah and the honorific phrases are never emphasised.

## Engines (the video's AI mode, docs/DECISIONS.md X7 / R18)

- Paid and Mixed: ProviderEngine - one batched request (at most 120 captions each) through
  ai_budget.GuardedProvider, estimated first and shown to the owner (confirm). What leaves the PC: the caption
  texts with placeholders and the glossary's spellings.
- Local: LocalModelEngine - IndicTrans2 distilled 200M, CTranslate2 int8, on the CPU. Nothing leaves the PC.
- Tests and the command's example: FakeEngine (a small word list). Nothing leaves the PC.

Translation is not in ai_budget.MIXED_PAID (another batch's file); caption_translate routes Mixed to the paid side
itself, as the brief asked. With no paid connection, no consent or no budget the sentence says what is needed.

## The local model: a download-on-request that refuses until its checksum is recorded

- IndicTrans2, AI4Bharat: code and weights MIT (https://github.com/AI4Bharat/IndicTrans2, read 2026-11-13 through
  report 01: Urdu supported, distilled 200M, CTranslate2 int8 on CPU). The "eng_Latn" / "urd_Arab" language codes
  and the en-indic / indic-en split are from memory (unverified): check them on the official page before use.
- **No checksum is recorded** (caption_translate.LOCAL_MODEL, files.sha256 empty), so local_model_status says "not
  on this PC" and download_local_model refuses. Cutroom never downloads it by itself.
- To enable it later: download the two converted model folders by hand from the official release, zip each as
  en-indic.zip / indic-en.zip, record url and SHA-256 in LOCAL_MODEL, install the optional packages ctranslate2 and
  sentencepiece, and test on 10 minutes of the owner's recordings (quality for Urdu Bayans is unmeasured).
- Avoid NLLB-200 and SeamlessM4T (CC-BY-NC, non-commercial; from memory, report 01 says verify).
- IndicTrans2 also wants its own text normalisation (IndicProcessor) before and after; LocalModelEngine does not do
  it yet, and placeholders may not survive it. Untested: no model on this PC.

## Two lines of 42

Every translated caption keeps its caption's In and Out and is at most two lines, broken where the longer line is
shortest (a break after punctuation preferred), never before an honorific. A translation too long for 84 characters
still gets two lines and a note ("shorten it or split the caption").

## Key-word emphasis: what the renderer reads

Graphic.emphasis_words (the words as written) and Graphic.emphasis_color (#RRGGBB, "" = the text colour).
caption_emphasis.emphasised_indices(graphic) gives the positions in graphic.text.split() to draw bold in
emphasis_color. Drawing it (graphics_renderer, media_engine's native word highlight) is the integrator's.
