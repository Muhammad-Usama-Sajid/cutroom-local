# Enhance speech: the model, the licences and what it measured on this PC

Written 14 November 2026 for plan version 2, Phase C "Enhance speech (DeepFilterNet)" (C14; wave 2 batch H1). The
module is `speech_enhance.py`; the Sound panel's entry is "Repair > Enhance Speech (AI)..." (its line says the
small AI model runs on this PC; "Enhance speech (AI, on this PC)..." was too wide for the 320 px panel); the
command is `audio.enhance_speech` (owner-only: `auto_plan.NOT_FOR_MODELS`). The owner allowed the model downloads
on 14 November (QUESTIONS/ANSWERED.md section 11).

## The choice

The deep research of 13 November (docs/research/deep-2026-11-13/, reports 02 and 05) found DeepFilterNet's last
release is v0.5.6 from 2023 and recommended its successor DPDFNet and the tiny GTCRN, both packaged by sherpa-onnx.

| Candidate | Code licence | Weights licence (checked separately) | Rate | Size | Chosen |
| --- | --- | --- | --- | --- | --- |
| **DPDFNet-2 48 kHz "hr"** (Ceva; arXiv 2512.16420, DeepFilterNet2 with dual-path RNNs) | Apache-2.0 (github.com/ceva-ip/DPDFNet) | **Apache-2.0**: the Hugging Face model card's `license: apache-2.0` field (huggingface.co/api/models/Ceva-IP/DPDFNet, read 14 Nov 2026); no other terms on the card | 48 kHz | 10.5 MB | **Yes: "Studio (48 kHz)", the default** |
| **GTCRN** (Rong et al., ICASSP 2024; 48 K parameters) | MIT (github.com/Xiaobin-Rong/gtcrn; the weights are in the same repository) | MIT | 16 kHz | 0.54 MB | **Yes: "Fast (16 kHz)"** |
| DPDFNet-8 48 kHz | Apache-2.0 | Apache-2.0 | 48 kHz | 14.2 MB, 3x the work of DPDFNet-2 | No: DPDFNet-2 is already slower than real time on one core here |
| DeepFilterNet3 | MIT / Apache-2.0 | MIT / Apache-2.0 | 48 kHz | 26 MB | No: unmaintained since 2023, and DPDFNet is its successor |
| MossFormer2 SE 48K | Apache-2.0 | Apache-2.0 | 48 kHz | ~229 MB | No: slow on CPU, over this task's size budget |
| Resemble Enhance, VoiceFixer | MIT | not stated / unclear | - | - | No (weights' licence unclear, need torch) |

**No new Python package.** Both files are streaming ONNX models (one STFT frame and the model's state in, the cleaned
frame and the new state out), so they run on the ONNX Runtime Cutroom already ships (`onnxruntime` 1.31.1,
`onnx_runtime.session`). sherpa-onnx 2.0.1 (Apache-2.0; it has Python 3.13 Windows wheels) was installed only in a
scratch environment as the reference; its framing is rebuilt in NumPy in `speech_enhance._Channel`:

- the STFT of kaldi-native-fbank / torch.stft: centred, reflect padding of n_fft / 2, no normalisation; DPDFNet
  n_fft 960, hop 480, the Vorbis window `sin(pi/2 * sin^2(pi (n + 0.5) / N))`; GTCRN n_fft 512, hop 256, the
  square root of the periodic Hann window;
- the inverse: overlap-add of the windowed frames divided by the sum of the squared window;
- DPDFNet's first state: zeros, with the ERB norms (`erb_norm_init`, 481 values) at the start and the spectrum norms
  (`spec_norm_init`, 96 values) after them, read from the model file's own metadata; GTCRN's three caches start at
  zero (conv 2x1x16x16x33, tra 2x3x1x1x16, inter 2x1x33x16);
- DPDFNet answers **4 frames (40 ms) late**: sherpa-onnx shifts its output by 2 x 960 = 1920 samples; Cutroom feeds
  1920 samples of silence after the sound and drops the first 1920 of the output. GTCRN has no delay.

Checked against sherpa-onnx's own `OfflineSpeechDenoiser` on 20 s of a NASA talk (nasa_60_seconds_janet_lane, from
5 s) with pink-ish noise at 5 dB SNR: the largest difference of the outputs is 1.1e-7 (GTCRN) and 7.5e-5 (DPDFNet,
float32 rounding over 2 000 frames); both outputs line up with the clean speech at lag 0. With a stand-in model that
only delays each frame, the framing gives the input back to 1e-16 at every length (tests).

## The files (pinned; checked on every load)

| Model | File | Source (pinned) | Size (bytes) | SHA-256 |
| --- | --- | --- | --- | --- |
| dpdfnet2-48k | dpdfnet2_48khz_hr.onnx | https://huggingface.co/Ceva-IP/DPDFNet/resolve/dd6818d00f50c836fed43a6243ebe49116de5964/onnx/dpdfnet2_48khz_hr.onnx (revision dd6818d0, 5 July 2026) | 10 493 337 | 7f0575a5cec0ba4ffd8f8bd657e06d007e4ccdd955d76faab922b9d3291dc14b |
| gtcrn-16k | gtcrn_simple.onnx | https://github.com/k2-fsa/sherpa-onnx/releases/download/speech-enhancement-models/gtcrn_simple.onnx (release `speech-enhancement-models`, 10 March 2025; its checksum.txt lists the same SHA-256) | 535 638 | e77603ac0c23dac3227dd2d7135b3a585cbee2679048aecfa886657d3ae1b534 |

sherpa-onnx's own re-export of DPDFNet-2 48 kHz (same release, 10 596 848 bytes, SHA-256 0b399f8a...) has the same
inputs and metadata; Cutroom takes the licensor's file from Hugging Face instead. Where they are:
`<data>/models/speech_enhance/<file>` (`speech_enhance.model_path`); `download_model(data_dir, key, agreed=True)`
fetches through `ai_local.download` (resuming, retrying) and removes a file whose size or SHA-256 differ;
`load_runner` checks both again before every load. Installed for real on 14 November into the owner's
`%LOCALAPPDATA%\Cutroom Local\models\speech_enhance` with that function; copies for the tests are in
`test_media/models/speech_enhance` (not in git; the tests skip with the reason when they are absent).

## How a clip is cleaned

- FFmpeg decodes the clip's source range at the model's rate (48 or 16 kHz), mono or stereo as the media, through a
  pipe; 2 s blocks go through the model as they arrive; the WAV is written as it goes (16-bit, the model's rate).
  Progress and cancel between blocks; a cancel removes the part file.
- **Length identical:** the WAV holds exactly duration_ms x rate / 1000 samples; the timing never changes.
- **Strength (mix):** Gentle 50 %, Normal 85 % (the default), Full 100 % of the model's voice; the rest is the
  original, lined up to the sample. Full leaves digital silence between words (a gated sound); Normal leaves the
  room's quiet 16 dB down.
- **Stereo:** two sides that are the same are worked out once; when they differ each side has its own model state
  (twice the work).
- **Long clips in pieces (DPDFNet only):** a clip of a minute or more is cut into up to 4 pieces (half the
  processors) cleaned at once, one thread each (ONNX Runtime and NumPy's FFT release Python's lock). Every piece
  decodes from the clip's start and trims by sample, so the pieces line up exactly; a later piece first hears 3 s of
  the sound before it, and the 40 ms after it. Measured: after 3 s the piece's output differs from one continuous
  run by -48 dB at the seam (after 1 s: -41 dB), which cannot be heard. GTCRN's state never settles (-12 dB after
  3 s), so GTCRN always runs as one piece.
- **Recitation:** a clip holding a protected range or the Recitation profile is refused unless the owner ticks
  "Enhance the recitation too (my choice)"; Gentle is chosen for him there.

## Measured on this PC

The owner's laptop: Intel Core i7-8665U (4 cores, 8 threads), 7.8 GB. **Other helpers' test runs kept the processor
at 89-100 % during every measurement**, so these are slow-case numbers; the panel and the dialog measure again on
the owner's PC each session (`speed_line`).

Time per frame, ONNX Runtime alone (zeros in, 200 runs): DPDFNet-2 48 kHz 12-16 ms with one thread (a frame is
10 ms of sound), 12 ms with two, 19 ms with four; GTCRN 5 ms (a frame is 16 ms). One thread per piece and several
pieces at once is the fastest way on this PC.

Synthetic speech (the test's voice: pulse trains through vowel formants) in white noise at 5 dB SNR, SI-SDR:

| Model | Full | Normal | Gentle |
| --- | --- | --- | --- |
| DPDFNet-2 48 kHz | 4.99 -> 12.26 dB | 12.85 dB | 9.93 dB |
| GTCRN 16 kHz | 4.99 -> 14.13 dB | 13.61 dB | 9.64 dB |

The NASA talk with pink-ish noise at 5 dB SNR (20 s, the comparison above), Full: DPDFNet 5.0 -> 10.5 dB, GTCRN
5.0 -> 7.4 dB. On real speech DPDFNet is clearly better; GTCRN also cuts everything above 8 kHz (a 16 kHz model).

test_media's speech files through `enhance_clip_media` (the clip from 0, at most 300 s, strength Normal 85 %; the
WAV checked to hold exactly duration x rate samples in every row). "Floor" is the 10th percentile and "speech" the
95th percentile of the 20 ms frame levels (dBFS); loudness is FFmpeg's integrated loudness (LUFS). Real-time factor
= seconds of work per second of sound (below 1 is faster than real time), with the processor shared as said above.

| File | Length | Model | Pieces (sides) | Real-time factor | Floor | Speech | Loudness |
| --- | --- | --- | --- | --- | --- | --- | --- |
| commons_apollo13_..._noisy.ogg (radio static) | 178 s | DPDFNet | 4 (2 different) | 1.14 | -31.0 -> -50.4 | -10.9 -> -21.2 | -13.7 -> -22.8 |
| same | 178 s | GTCRN | 1 (2) | 0.76 | -31.0 -> -49.0 | -10.9 -> -18.5 | -13.7 -> -18.7 |
| nasa_60_seconds_janet_lane (quiet room) | 60 s | DPDFNet | 1 (2 different) | 2.91 | -45.4 -> -62.9 | -28.2 -> -32.8 | -33.7 -> -35.9 |
| same | 60 s | GTCRN | 1 (2) | 0.58 | -45.5 -> -62.1 | -28.2 -> -34.3 | -33.7 -> -37.5 |
| nasa_behnken_demo2_mission (dual mono, clean) | 300 s | DPDFNet | 4 (1) | 0.58 | silent -> silent | -20.1 -> -23.1 | -25.1 -> -25.2 |
| nasa_podcast_small_steps_186 (studio podcast) | 300 s | DPDFNet | 4 (2 different) | 0.75 | -49.9 -> -57.2 | -12.3 -> -15.6 | -19.2 -> -19.5 |

The same 60 s talk at Full in one piece: real-time factor 3.73, and 1.69 in 4 pieces (2.2 times faster with the
processor busy); Full leaves digital silence between words (floor -120 dB). So for an hour-long Bayan recorded in
stereo with two different sides, DPDFNet takes about one hour on this laptop while it is busy, and about 35 minutes
(0.58) for a mono or dual-mono recording; GTCRN takes 35-45 minutes in one piece. The loud Apollo file lost 9 dB of
loudness because most of what was loud was the static itself; after Enhance speech the owner's loudness step
(Auto-match) brings the level back. Before / after files of this run: the scratchpad of the 14 November session
(not kept).

## What is not done

- Nobody has listened yet: the numbers say the noise goes; whether a Bayan sounds natural at Normal is for the
  owner's ears (the default can change after he listens).
- DPDFNet removes noise, not much room echo: Reduce echo (dereverb.py, WPE) is the tool for a hall.
- No GPU (DirectML) build: ONNX Runtime's CPU build only.
