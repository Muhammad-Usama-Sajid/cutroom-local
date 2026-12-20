# Better Urdu speech: whisper turbo and the benchmark harness (wave 2 J)

Written 14 November 2026 (deep research 2026-11-13, report 02 section C; README rows 13-14). The owner allowed the
model downloads on 14 November (QUESTIONS/ANSWERED.md section 11).

## What changed

- `transcription.py`: the Accurate mode is whisper **large-v3-turbo, quantised q5_0** (it was already pinned on 12
  November; now it is downloaded on this PC and its label says "Accurate (turbo; slower, much better Urdu)").
- `asr_bench.py` (new): transcribes every clip of a folder with every installed whisper model and writes
  `asr-bench.md` / `asr-bench.json`: a WER table when a reference transcript sits beside a clip
  (`<clip>.ref.txt` / `<clip>.txt` for the whole clip, `<clip>.srt` / `<clip>.vtt` timed, cut to the part
  transcribed), else the times and the texts side by side for the owner to judge. WER is counted after
  `speech_cleanup.normalize` (text_fold's folding): Urdu / Arabic letter variants, harakat and punctuation do not
  count as errors.

  Run: `.venv\Scripts\python.exe asr_bench.py "D:\Bayans\test" --language ur --seconds 600`

## The model downloaded

| File | Source (pinned) | Licence | Bytes | SHA-256 |
| --- | --- | --- | --- | --- |
| `ggml-large-v3-turbo-q5_0.bin` | huggingface.co/ggerganov/whisper.cpp, revision `5359861c739e955e79d9a303bcbc70fb988958b1` | MIT (OpenAI Whisper; whisper.cpp) | 574 041 195 | `394221709cd5ad1f40c46e6031ca61bce88931e6e088c188294c6d5a55ffa7e2` |
| `ggml-silero-v6.2.0.bin` (voice activity, came with it) | huggingface.co/ggml-org/whisper-vad, revision `9ffd54a1e1ee413ddf265af9913beaf518d1639b` | MIT | 885 098 | `2aa269b785eeb53a82983a20501ddf7c1d9c48e33ab63a41391ac6c9f7fb6987` |

Installed through the app's own flow (`transcription.download_model("large-v3-turbo-q5_0", data_dir)`, which checks
size and SHA-256 before the file is used) into `%LOCALAPPDATA%\Cutroom Local\models\whisper\`. It took 170 s.

## Urdu fine-tunes: checked, none taken

| Candidate | Licence | Why not now |
| --- | --- | --- |
| `kingabzpro/whisper-large-v3-turbo-urdu` (revision `62345c2e`; 26.2 % WER on Common Voice 17 Urdu, card) | Apache-2.0 | Only as a 3.2 GB float32 safetensors file: a whisper.cpp ggml file has to be made with `convert-h5-to-ggml.py` (needs torch / transformers) and quantised; the download alone is over this task's 900 MB limit. The best next step - see below. |
| `Loudness-ai/urdu-sukhan-asr-v1` (turbo, ggml q4 / q5 / q8 ready) | **CC-BY-NC-4.0** | Non-commercial: refused. |
| `bhaskaro/ainotes-whisper-urdu-medium-q5_1` (586 MB, from `ihanif/whisper-medium-urdu`) | Apache-2.0 | Over the size limit together with turbo; and see the next row. |
| `bhaskaro/ainotes-whisper-urdu-q5_1` (190 MB, from `Abdullah17/whisper-small-urdu`, 41.7 % WER CV11; 32.6 % on 24 FLEURS clips per its card) | Apache-2.0 | Its card says the fine-tune **must run with `no_timestamps`** (its timestamp tokens were never trained: 47.5 % against 14.9 % WER on Hindi). FFmpeg's whisper filter has no such option, so through Cutroom's engine it would write fluent, unrelated text. Not offered. |

The same timestamp problem may apply to any fine-tune trained on plain transcripts, so a fine-tune must be measured
through FFmpeg's whisper filter (asr_bench does exactly that) before it is offered.

## Measured on this PC

No Urdu reference transcript exists in test_media, so no Urdu WER yet. On Arabic recitation (docs/research/quran-asr.md,
same day, a loaded PC) turbo beat small clearly (WER 17.2 % against 48.3 % on Al-Fatiha murattal, 2.8 % against
50.0 % on Az-Zalzalah) at about the same time (FFmpeg's filter ran 7-13 times slower than real time for both while
other helpers were running). A run of asr_bench on test_media's three Urdu clips (45 s each; base, small, turbo)
was started on 14 November; its asr-bench.md (times and the texts side by side) is to be copied here when it ends.

## Next

1. The owner's own test: 10 minutes from three of his Bayans, corrected once by hand as `<clip>.ref.txt` (research
   question 6: ask before using his files). Then `asr_bench.py` picks the default by measured WER and speed.
2. Convert `kingabzpro/whisper-large-v3-turbo-urdu` (Apache-2.0) to ggml q5_0 on a PC with room (3.2 GB download,
   torch for the conversion only), check that it keeps timestamps through FFmpeg's filter, and pin it as "Urdu
   (fine-tuned)" if asr_bench shows it better on the owner's clips.
