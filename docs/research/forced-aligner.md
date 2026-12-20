# The forced aligner: models, licences, checksums

Written 13 November 2026 for plan version 2, Phase C "Forced aligner" (research 5.2 "WhisperX, Omnilingual ASR").
The module is `forced_aligner.py`; the command is `caption.retime_words`; the interface is the Captions panel's
Re-time Words and Import Script..., and Editing Tools > Re-time Caption Words. Everything below was read from the
Hugging Face API, the sherpa-onnx documentation and the model cards on 13 November 2026. On 14 November 2026 (the
owner's permission, QUESTIONS/ANSWERED.md section 11) the default model was downloaded and installed and every token
table's checksum recorded (see "Recorded on 14 November 2026" below).

## What the aligner does

Given the words of a text and a range of a recording, it returns each word's start and end in the recording's
own time, so the spoken-word highlight follows a corrected caption, a pasted script becomes captions with exact
word times, and (later) Quran verse boundaries can be placed by their words instead of proportionally.

Two engines, both offline:

1. **DTW, always there, no model.** The text's words are aligned to the words whisper heard (the recording's
   transcript words, `Source.transcript_words`) by dynamic programming with warping steps: a match, a text word
   whisper did not hear, a heard word that is not in the text, two text words heard as one, one text word heard
   as two. Words unique to both lists are matched first (as a diff tool does), so a 1 500-word script aligns in
   well under a second. A matched word takes whisper's own time. The words between matches are placed by the
   recording's syllable energy - the speech map's level per 20 ms (`speech_map.SpeechMap.levels`, cached once per
   recording): the bursts of sound in the gap, split where the level dips 5 dB between two peaks, are shared out
   to the words by their estimated syllable count - and by their letters when the sound cannot tell. Measured on
   a synthetic recording (tone bursts as syllables, a fake whisper list with a misspelling, a missed word and an
   extra word): every word within 60 ms, most exactly on the burst edges (`tests/test_forced_aligner.py`).
2. **CTC, optional, through ONNX Runtime** (`onnx_runtime.py`, decision R19). A CTC speech model gives per 20 ms
   frame the probability of every character and of "blank"; the Viterbi forced path through the text's tokens
   gives each token's frames, so each word's time - no transcript needed. The DTW result is refined window by
   window (20 s of words, 300 ms of sound around each), so a long script never goes through the model whole and
   a window the model cannot align keeps its DTW times. Tested with a fake model (a log-probability matrix): the
   path is exact.

## The models

| Key in `CTC_MODELS` | Model | Languages | Licence | Download | SHA-256 (published) |
| --- | --- | --- | --- | --- | --- |
| `omnilingual-300m-int8` (default) | Meta's Omnilingual ASR CTC 300M, sherpa-onnx's ONNX export, int8 | 1 600+ (Urdu, Hindi, Arabic, English, Punjabi, Bengali, Persian among them) | Apache-2.0 | `model.int8.onnx` 365 352 120 bytes (349 MB) + `tokens.txt` 86 423 bytes | `e7c4e54ee4c4c47829cc6667d5d00ed8ea7bef1dcfeef0fce766f77752a2726c` |
| `parseh-arabic` | Parseh Arabic aligner (wav2vec2 XLSR-53 Arabic fine-tune by jonatasgrosman, ONNX int8) | Arabic | Apache-2.0 | `model.int8.onnx` 356 303 343 bytes + `vocab.json` 507 bytes | `b9829586625dca46c28eaf6654c7e4d6956738eb3b128c77fcb3ef9df31e5b75` |
| `parseh-english` | Parseh English aligner (wav2vec2 XLSR-53 English fine-tune, ONNX int8) | English | Apache-2.0 | `model.int8.onnx` 356 284 613 bytes + `vocab.json` 300 bytes | `731ccae6a5d1cddce647cd7c4a2faef9fb31d4a12eab64714e9ff7b6048e7d7b` |

Sources (each pinned to a revision in `CTC_MODELS`):

- Omnilingual: `https://huggingface.co/csukuangfj/sherpa-onnx-omnilingual-asr-1600-languages-300M-ctc-int8-2025-11-12`
  (revision `6abf1ece20cd2308bdb7d13cd78ec1c44fa4c094`, 14 November 2025). It is the k2-fsa / sherpa-onnx export
  (`scripts/omnilingual-asr/export-onnx.py`, opset 14, MatMul weights quantised to 8 bits) of Meta's
  `facebook/omniASR-CTC-300M` (Apache-2.0; the original is a 1.30 GB fairseq2 checkpoint, SHA-256
  `4d31c6a7725a03e90cf26080c67361928755a9f43d322dd574145fbe91c76aec`, usable only with PyTorch and fairseq2, so not
  from Cutroom). The same export is published as
  `https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-omnilingual-asr-1600-languages-300M-ctc-int8-2025-11-12.tar.bz2`;
  a float32 export and a 1B export exist too (1B int8: about 1 GB; not offered, this PC has 8 GB).
  The model takes raw 16 kHz samples (`x`, shape (N, samples), float32) and returns unnormalised `logits`
  (N, frames, 9 812); Cutroom applies log-softmax. The token table is one character per token (no SentencePiece
  word marker): index 0 `<s>`, 1 `<pad>`, 2 `</s>`, 3 `<unk>`, 4 a space, then letters of every script. The CTC
  blank is index 0 (fairseq and fairseq2 wav2vec2-CTC use the first token as the blank; sherpa-onnx decodes it so);
  words are separated by the space token. `tokens.txt` has no published checksum (a text file outside Git LFS):
  its SHA-256 `a7a044c52cb29cbe8b0dc1953e92cefd4ca16b0ed968177b6beab21f9a7d0b31` was recorded from the file
  downloaded at the pinned revision on 14 November 2026, and it is also checked by its size and its 9 812 lines.
  Licence: the model's own card says "Omnilingual ASR code and models are released under the Apache 2.0" (read 14
  November 2026; `facebook/omniASR-CTC-300M` is tagged apache-2.0).
- Parseh Arabic: `https://huggingface.co/parseh/aligner-ar` (revision `088bb8afed49b11e2a29a7a9b947b479e9ef3eaa`),
  from `jonatasgrosman/wav2vec2-large-xlsr-53-arabic` commit `af46c2d8`, itself from
  `facebook/wav2vec2-large-xlsr-53` (Apache-2.0). Input `input_values` (zero-mean, unit-variance 16 kHz samples,
  at least 400), output `logits` (1, frames, 51); 320 samples a frame (20 ms); `<pad>` = 0 is the blank; `|` = 4
  separates words; letters without harakat. Parseh's card: int8 and fp32 give the same frame argmax (1.0) and the
  same word starts; 30 s align in 4.8 s on a CPU with 2.9 GB peak memory. `vocab.json` (507 bytes): SHA-256
  `96a92ff9bd106f825c878f502fe341f9f0488ace92d3c76dc40a6b30296efedd` (recorded 14 November 2026).
- Parseh English: `https://huggingface.co/parseh/aligner-en` (revision `c0f8960268a23db8e3705ef24d3236e419739975`),
  from `jonatasgrosman/wav2vec2-large-xlsr-53-english`; the same shape (51 tokens, blank 0, `|` = 4). `vocab.json`
  (300 bytes): SHA-256 `1ec5eeced764da0e4a4d2e95c1c3470c3235222db0182088beac3e7c67eda8ff` (recorded 14 November
  2026; only the two token tables of the Parseh models were fetched, their model files were not).

Not chosen: `MahmoudAshraf/mms-300m-1130-forced-aligner` and torchaudio's `MMS_FA` (Meta's MMS aligner, the one
WhisperX-style tools use) - CC-BY-NC-4.0, non-commercial, so never in Cutroom; the Omnilingual LLM models (not CTC,
no frame path); whisper's own word times (already the DTW engine's first signal). No Urdu or Hindi
wav2vec2 aligner with an ONNX export and an Apache / MIT licence was found: the Omnilingual model covers both.

## How a model gets onto the PC

Only after the owner agrees. `forced_aligner.download_model(key, data_dir, agreed=True)` refuses anything but
`agreed=True` (`AgreementNeeded`); the window asks once per session with `agreement_text(key)` (the size, the
source, the licence, "nothing is sent anywhere") when ONNX Runtime is installed and no model is. Files go through
`ai_local.download` (resuming, retrying), then every file is checked here again against its published size and
SHA-256 and removed when wrong; the record `<data>/models/aligner/<key>/install.json` holds the paths, the licence,
the source and the digests found. Without ONNX Runtime, or when a file does not load, `load_model` returns None and
the DTW engine works alone - nothing in Cutroom depends on the model.

## Where it is used

- Captions panel > menu > **Re-time Words**: the open caption's words (typed words are saved first), the recording
  under it (`forced_aligner.recording_under`: a transcribed clip first), the measurement as a job, then
  `caption.retime_words` with the measured times (one undo). Editing Tools > **Re-time Caption Words** does the
  same for the selected captions (or the panel's open one), all in one undo step.
- Captions panel > menu > **Import Script...** (also in the empty state): the pasted script's words are timed to the
  selected recording; each script line becomes captions of at most 42 characters with the words' times
  (`forced_aligner.script_cues`, then the usual readable timing), inserted as one undo on a new Captions track.
- `caption.retime_words` without `words`: the DTW engine on the transcript words only (no sound) - what a plan,
  an agent or the MCP server gets.
- Quran verses (quran_captions.py, read-only in this task): `_checked` places verse boundaries proportionally when
  the caller gives no `times`. The hook: for a certain match, `forced_aligner.align_in_media(path, words,
  heard_in(source.transcript_words, start, end), start_ms=start, end_ms=end, data_dir=...)` with `words` = the
  verified verses' tokens joined (`" ".join(quran.verse(sura, v) for v in verses).split()`) gives each token's
  time; a verse's time is its first token's start to its last token's end. The Quran dialog (quran_dialog.py)
  would call it in its job and pass the result as each match's `times` - no change to `_checked` is needed.

## Recorded on 14 November 2026

- Every file of the three models now has a SHA-256 in `CTC_MODELS` (the token tables too), so a changed file of
  any kind is removed, never used (tests/test_forced_aligner.py checks the refusal, and the real default model's
  files when `test_media/models/aligner/omnilingual-300m-int8/` holds them; skipped otherwise).
- The default model was installed on the owner's PC through `download_model("omnilingual-300m-int8", data,
  agreed=True)` itself (ai_local.download for the model, the small-file fetch for the token table, then every
  check): 107 s for 349 MB; `<data>/models/aligner/omnilingual-300m-int8/install.json` holds the record.
- First real run (this 8 GB laptop): the first 30 s of `golden/talking_head/nasa_60_seconds_janet_lane_1080p.mp4`
  (9 caption cues, 67 words, given without any whisper words), each cue's first word compared with the cue's start
  in the NASA captions: DTW alone (syllable energy) mean 668 ms off (median 677, worst 1 121); with the CTC model
  mean 102 ms (median 95, worst 231) - the captions' own times are only that exact. Loading the model 18 s, the
  CTC pass 37 s for 26 s of speech (two windows).

## Status (13 November 2026, updated 14 November)

Built and tested: the module, the command, the panel actions, the window action, this record, and one real run of
the default model (above). Not done: the CTC engine's accuracy on Urdu, Hindi and Arabic speech, the Parseh models
(not downloaded), the Quran hook not wired.
