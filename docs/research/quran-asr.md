# A second ear for recitation: NVIDIA's Arabic FastConformer (wave 2 H2)

Written 14 November 2026 (deep research 2026-11-13, report 02 rank 1 and rank 7). The owner allowed the model
downloads on 14 November (QUESTIONS/ANSWERED.md section 11). Module: `quran_asr.py`; the rule:
`quran_match.second_opinion`; tests: `tests/test_quran_asr.py`.

## The model

NVIDIA FastConformer-Hybrid Large (ar), `nvidia/stt_ar_fastconformer_hybrid_large_pcd_v1.0`: 115M parameters,
Arabic with diacritics, trained on about 1 100 hours including **390 hours of EveryAyah Quran recitation**; WER on
EveryAyah 6.55 % (Transducer) / 7.61 % (CTC), greedy, per its card. Licence **CC BY 4.0**: commercial use allowed,
attribution required.

Cutroom uses its **CTC head only**, as an ONNX export with the sound preprocessing (mel features) inside the graph,
so the input is raw 16 kHz samples (`audio_signal`, `length`) and the output is `log_probs` (frames x 1 025; the
blank is 1 024; one frame is 80 ms). The export and its mixed int4 / int8 quantisation were made by
github.com/Cyberistic/offline-quran-validation (MIT; its export script loads `nvidia/stt_ar_fastconformer_hybrid_large_pcd_v1.0`
itself - NVIDIA's base, not a fine-tune) and released by the Tilawa project (github.com/yazinsai/tilawa, MIT) as
release **v0.2.0** (30 June 2026), whose notes say "FastConformer assets are MIT / NVIDIA CC-BY-4.0".

| File | Bytes | SHA-256 |
| --- | --- | --- |
| `fastconformer_full_mixed.onnx` | 88 307 366 | `4767182cd92975869f81a7e32700b14ca2b04e8dc97a15ff220a8697f4639488` |
| `vocab.json` (1 025-token SentencePiece BPE vocabulary) | 21 062 | `c55877f3bff8bc3aaefc160e8c2fb88cb349088d092513d40210ccfe535e671b` |
| `tokenizer.model` (SentencePiece; read for its merge scores, no package needed) | 254 806 | `1fcfa104fa448c979cc2537788947c6516827f403ecdc55c4895b77d28630ba4` |

Source: `https://github.com/yazinsai/tilawa/releases/download/v0.2.0/<file>`. The three SHA-256 values are the
same in GitHub's asset digests and in the release's own `export_metadata.json`; the downloaded files matched.
Installed in `%LOCALAPPDATA%\Cutroom Local\models\quran_asr\fastconformer-ar-ctc\` (with `install.json`). The
files are checked against these values when downloaded and again when loaded (`quran_asr.verify`).

**Attribution** (for the About / licences page; `quran_asr.ATTRIBUTION`): "Quran recitation model: NVIDIA
FastConformer-Hybrid Large (ar), stt_ar_fastconformer_hybrid_large_pcd_v1.0, by NVIDIA, licensed CC BY 4.0. Changed:
only the CTC head is used, exported to ONNX and quantised (by the Tilawa project, v0.2.0, from
Cyberistic/offline-quran-validation; MIT)."

### Exports not used

- `adnanfet/khatma-model` (89 MB, CC BY 4.0, revision `35999927`): the same model, but in a Khatma-specific
  package "unpacked in the browser before the ONNX session is created" - not a plain ONNX file.
- `Muno459/fastconformer-quran` and every Tilawa Zipformer model (`zipformer_*`, the 0.x phoneme models): **NPL
  (Quran-Lab No-Profit License)** - no monetisation, share-alike. Refused.
- Tilawa's newer `spliced-clean` listener (models-v1, CC BY 4.0, 25 / 68 MB): a phoneme model distilled from
  muaalem (MIT); a candidate third check later (its phoneme follower is TypeScript - porting is the work).

## How it is used

1. **Its own words.** CTC greedy decoding (best token per frame, repeats and blanks out; "▁" starts a word) gives
   words with times; `quran_match.match` finds verses in them exactly as in Whisper's words. Long sound is cut into
   18-30 s chunks at the quietest point (a pause between verses).
2. **The agreement rule** (`quran_match.second_opinion`):
   - Whisper certain + the model heard the same verses there -> certain ("agrees").
   - Whisper certain + the model heard a different verse -> Possible ("differs"); + it heard nothing there ->
     Possible ("missing").
   - Whisper uncertain only because its words differed + the model's own match is **strong** -> certain.
     Strong = certain by every quran_match rule, confidence >= 0.85, and Tanzil's words, force-aligned to its
     frames, with a mean peak probability >= 0.5.
   - A verse only the model heard: certain only when strong ("alone"), else Possible. Verses inside an agreeing
     match of the model that Whisper did not hear (Whisper 12:3, the model 12:1-3) are added the same way, certain
     only when the model's match is strong and they are complete and at least four words.
   - Where the two disagree, the model's passage is added too, as Possible ("Whisper heard a different verse
     here"), so the owner sees both readings.
   - A sura's Basmala that Whisper made certain stays certain when the model heard that sura's verse 1 within 4 s
     after it (the same rule quran_match already uses for the Basmala); the model often runs its last two words
     together, so it seldom finds the Basmala as a match of its own.
   - Ambiguous (a verse repeated word for word, 55:13), partial, too-short and Basmala matches never become certain
     here: the second ear cannot settle those (R17 / X3 / X4: never certain on doubt).
3. **Exact word times.** The verified Tanzil words of every match are force-aligned to the frames
   (`forced_aligner.viterbi`), in today's spelling with harakat (`model_word`: alef wasla as alef, the superscript
   alef written except in al-Rahman / hadha / dhalika / ilah / lakin, salat's waw seat as alef, the small waw / ya
   dropped, Quranic marks dropped) and without harakat; the path the frames fit better wins. The result is
   `Match.word_times` ([start_ms, end_ms, word] in source time) and `Match.ear_fit`.

## Measured on this PC

14 November 2026, this laptop (4 cores, 8 GB) while two or three other helpers were running - the times are slow
for every engine, so compare them with each other, not with published numbers. Material: test_media's recitations
(Wikimedia Commons, Aaqib Azeez; a live Yusuf recitation). WER is on folded words (quran_match.normalize: no marks,
one alef / ya / ha form), against Tanzil's text of the verses recited, with the ta'awwudh (and a sura's Basmala) left
out of the transcript. Scratch scripts: the session's eval_quran.py / fit_check.py (not shipped).

| Recording | Length | Recitation model (CTC greedy) | Whisper small | Whisper large-v3-turbo q5_0 |
| --- | --- | --- | --- | --- |
| Al-Fatiha, murattal | 59 s | WER 6.9 %, 28 s (first run) | 48.3 %, 576 s | 17.2 %, 493 s |
| Al-Fatiha, mujawwad | 77 s | WER 20.7 %, 14 s | 124 %, 725 s | 93.1 %, 790 s |
| Az-Zalzalah, murattal | 72 s | WER 13.9 %, 13 s | 50.0 %, 488 s | 2.8 %, 509 s |
| Yusuf 1-22, live (first 120 s) | 120 s | (no WER: the exact verses heard are unknown), 21 s | 1 562 s | 1 339 s |

Loading the model: 15-31 s (ONNX Runtime prepares the int4 graph; the SHA-256 check is under 1 s). After that it
hears about 5 times faster than real time here; Whisper (FFmpeg's filter) ran 7-13 times SLOWER than real time on
the same PC at the same hour.

Matches (certain / Possible) before and after the second ear - no wrong verse was certain in any case:

| Recording | Whisper small alone | small + model | Whisper turbo alone | turbo + model |
| --- | --- | --- | --- | --- |
| Al-Fatiha murattal | 1:1-7 certain | 1:1-7 certain | 1:1-7 certain | 1:1-7 certain |
| Al-Fatiha mujawwad | 1:1-2 Possible, 1:6-7 certain | 1:1-7 certain (1:3-5 heard by the model only) | 1:1-2, 1:3-7 certain | the same |
| Az-Zalzalah | Basmala, 99:1-7 certain | Basmala, 99:1-8 certain | Basmala, 99:1-8 certain | the same |
| Yusuf (120 s) | nothing for sura 12 | 12:1-3 Possible | 12:3 certain | 12:1-2 Possible, 12:3 certain |

(The ta'awwudh is found as 16:98 and stays Possible: it is a part of that verse.)

How well Tanzil's words fit the model's frames (`ear_fit`, mean peak probability): the right passage 0.43-0.997
(0.60-0.81 for whole suras); eight wrong verses over the same sound 0.00-0.38, except very short ones ("Ya Sin", two
letters) up to 0.50 - which is why "strong" also needs quran_match's own certainty (four words or more).
Word times: the Basmala of Al-Fatiha mujawwad came out بِسْمِ 559-1438 ms, ٱللَّهِ 1838-1918 ms, ...; CTC frames are
80 ms, so a word's start is exact to about one frame, and its end can be early (the model fires on a word's first
sound): fine for a highlight that moves word by word, not for cutting.

## Tilawa's idea for later

Tilawa follows a recitation phoneme by phoneme with a state "locked / ambiguous / lost". Cutroom's matches map to it
(certain / Possible / no match); the follower itself (streaming, mistakes flagged per word) would need its
TypeScript engine ported and its CC BY 4.0 `spliced-clean-lite` model (25 MB). Not done.

## Hooks for other files (not changed here)

- `quran_dialog.py`: after Whisper's pass, call `quran_asr.match_recitation(path, cues, data_dir, start_ms=...,
  end_ms=...)` instead of `quran_match.match(cues)`; show `Match.second` in the status column; offer the download
  (`quran_asr.download_model(data_dir, agreed=True)` after `quran_asr.agreement_text()`).
- `quran_captions.py`: accept per-word times (`Match.word_times`) so verse captions get `graphic.word_times`
  (karaoke highlight) instead of `[]`.
- `forced_aligner.py`: nothing needed - `viterbi` is used as it is.
- The licences page: add `quran_asr.ATTRIBUTION`.
