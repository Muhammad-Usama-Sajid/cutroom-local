# Speaker detection: the method and the optional model

Plan v2 Phase C "Speaker detection" (speakers.py). Written 13 November 2026, offline; the model was downloaded,
checked and recorded on 14 November 2026 with the owner's permission (QUESTIONS/ANSWERED.md section 11).

## What Cutroom does without any model (works today)

- The speech map (speech_map.py) gives the stretches with a voice; pauses, music and noise are left out.
- Each stretch is looked at through windows of 1.5 s, 0.75 s apart. A window's "voice print" is the mean and the
  spread of MFCC 1-12 (numpy only; FFmpeg decodes the sound to 16 kHz mono).
- The voice prints are grouped by agglomerative clustering (average linkage, cosine distance, the recording's mean
  print taken away). The number of speakers is the grouping with the best silhouette, when that is at least 0.50;
  otherwise one speaker (with the model: its own rule, below). Fewer speakers win when the scores are within
  0.05. The owner can give the number (2, 3, 4).
- Windows become turns; a turn under 1 s joins the nearer neighbour (within 3 s); each turn has a confidence.
- Results are cached in `<data>/cache/speakers`, keyed by the file's size and its first and last MiB.

Measured on the test voices (two synthetic voices, tests/test_speakers.py): turns within 20 ms of the truth, the
count found automatically, one voice stays one speaker (best silhouette 0.43 for one voice, 0.53 or more for two).
On real recordings the MFCC voice print separates a man and a woman well and two similar voices less well; that is
what the optional model is for.

## The optional model (download on request only)

Wanted: Apache-2.0 or MIT only, an ONNX file, 16 kHz, 80 log-mel input.

- Chosen (speakers.SPEAKER_MODELS): 3D-Speaker CAM++ (ModelScope iic/speech_campplus_sv_en_voxceleb_16k), the
  ONNX export in sherpa-onnx's release "speaker-recongition-models" (sic), file
  `3dspeaker_speech_campplus_sv_en_voxceleb_16k.onnx`. Licence Apache-2.0: read again on 14 November 2026 on the
  ModelScope card ("Apache License 2.0") and in 3D-Speaker's LICENSE file (Apache License 2.0).
- Possible later: 3D-Speaker ERes2Net, Apache-2.0, but trained on Chinese speech.
- Not used: WeSpeaker ResNet34 VoxCeleb (pyannote/wespeaker-voxceleb-resnet34-LM), CC-BY-4.0; NVIDIA NeMo
  TitaNet, CC-BY-4.0 (neither is Apache-2.0 or MIT).

## The recorded file (14 November 2026)

| | |
| --- | --- |
| URL (fixed release tag) | `https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/3dspeaker_speech_campplus_sv_en_voxceleb_16k.onnx` |
| Release | sherpa-onnx tag `speaker-recongition-models` (sic), asset uploaded 14 October 2024 |
| Size | 29 596 978 bytes (28.2 MB) |
| SHA-256 | `357a834f702b80161e5b981182c038e18553c1f2ca752ed6cec2052365d4129b` |
| Graph | input `x` [N, T, 80] float32, output `embedding` [N, 512]; metadata: framework 3d-speaker, 16 kHz, feature_normalize_type global-mean |

Both numbers are in `speakers.SPEAKER_MODELS["campplus-en-voxceleb"]`. The file was installed on the owner's PC
through `speakers.download_model(data, agreed=True)` itself (ai_local.download, then the checksum again; 7.8 s).
A file with any other checksum is still never used, and a download that does not match is removed
(tests/test_speakers.py; the real file's check and one 512-number voice print run when
`test_media/models/3dspeaker_speech_campplus_sv_en_voxceleb_16k.onnx` is there, skipped otherwise).

## First real run (14 November 2026, this 8 GB laptop)

`golden/conversation/nasa_ksc_beutel_interviews_dutton_450p.mp4` (2 min 25 s, two men: Beutel asks, Dutton
answers; the captions name the speaker of each line, used as the truth, compared every 100 ms):

| Method | Speakers asked | Found | Turns | Agreement with the captions | Time |
| --- | --- | --- | --- | --- | --- |
| Built-in voice prints | automatic | 1 | 1 | 0.72 (all one speaker) | 1.5 s |
| Built-in voice prints | 2 | 2 | 32 | 0.68 | 0.7 s |
| CAM++ | automatic | 1 | 1 | 0.72 (all one speaker) | 20 s |
| CAM++ | 2 | 2 | 8 | **0.97** | 25 s |

(The times exclude the decoding and the speech map, 7 s.) So with the number of speakers given, the model separates
two similar male voices that the MFCC prints cannot. The automatic count said one speaker with either method then:
the best silhouette on this recording is 0.31, under MIN_SILHOUETTE 0.50, which was tuned on the synthetic voices.

## The automatic count with the model: its own rule (14 November 2026)

The model's prints group less tightly than the MFCC prints (a lower silhouette for the same voices), so they get
their own rule (`speakers.MODEL_MIN_SILHOUETTE`, `speakers.MODEL_MAX_SIMILARITY`, carried by `ModelEmbedder`; the
built-in prints keep MIN_SILHOUETTE 0.50). Measured with the real CAM++ file on every window (1.5 s, every 0.75 s)
of 14 recordings: the best silhouette of any grouping (2-6 groups, the recording's mean print taken away), and for
the two-group split the cosine of the two groups' mean prints (raw prints, each of length one: "do the groups sound
alike?").

| Recording | Truth | Windows | CAM++ best silhouette | Two groups' cosine | Built-in count | CAM++ old rule | CAM++ new rule |
| --- | --- | --- | --- | --- | --- | --- | --- |
| golden interview (Beutel / Dutton, 2:25) | 2 | 139 | 0.31 | 0.34 | 1 | 1 | **2** |
| golden podcast (Small Steps 186, 17:11) | 2 (host, guest) | 717 | 0.21 | 0.30 | 1 | 1 | **2** |
| Goddard colloquium, first 8 min | 2 (host's introduction, then the speaker) | 421 | 0.31 | 0.18 | 1 | 1 | **2** |
| synthetic two voices (tests, 6 turns) | 2 | 26 | 0.45 | 0.44 | 2 | 1 | **2** |
| synthetic two voices (tests, 4 turns) | 2 | 19 | 0.46 | 0.43 | 2 | 1 | **2** |
| synthetic one voice (tests) | 1 | 26 | 0.21 | 0.79 | 1 | 1 | 1 |
| NASA 60 Seconds, Janet Lane (1:00) | 1 | 46 | 0.17 | 0.56 | 1 | 1 | 1 |
| Behnken, Demo-2 (5:02) | 1 | 262 | 0.08 | 0.95 | 1 | 1 | 1 |
| Ghalib, Urdu (LibriVox, 2:33) | 1 | 103 | 0.13 | 0.88 | 1 | 1 | 1 |
| Taleem Aur Roti, Urdu (4:55) | 1 | 121 | 0.08 | 0.84 | 1 | 1 | 1 |
| Panchatantra, Hindi (LibriVox, 2:14) | 1 | 97 | 0.08 | 0.92 | 1 | 1 | 1 |
| Pickthall, Surah 54 in English (LibriVox, 4:51) | 1 | 246 | 0.06 | 0.96 | 1 | 1 | 1 |
| Apollo 13 air-to-ground, noisy (2:59) | several, radio | 84 | 0.14 | 0.53 | 1 | 1 | 1 |
| Sawal Ka Jawab, Urdu (4:47) | unclear (see below) | 240 | 0.27 | 0.06 | 2 | 1 | 2 |

One real voice reaches a silhouette of 0.17 at most; two real voices 0.21-0.31. The synthetic single voice reaches
0.21 (above the podcast's 0.206), so the silhouette alone cannot separate them; but its two halves still sound
alike (cosine 0.79), while every true pair is at most 0.44 (real pairs at most 0.34) and every single voice at least
0.56. So with the model a grouping counts as several speakers when BOTH hold:

- its silhouette is at least **0.15** (MODEL_MIN_SILHOUETTE: single voices 0.06-0.17, the podcast 0.21), and
- no two of its groups sound alike: the highest cosine between two groups' mean prints is at most **0.50**
  (MODEL_MAX_SIMILARITY: pairs 0.06-0.44, single voices 0.53-0.96).

Among the groupings that pass, the best silhouette wins (fewer speakers within 0.05), as before. The new rule gives
the right count on every recording with a known truth above, without splitting any one-person talk; the old rule
(0.50) said one speaker for every real conversation. The interview end to end with the automatic count: 2 speakers,
8 turns, agreement with the captions **0.97** (the same as with the count given), 9.4 s for the model. Not counted
as a check: Sawal Ka Jawab, read by its author, has a refrain of 2-3 s every ~16 s that both methods hear as a
second voice (cosine 0.06: very different; maybe another voice or music under it); Apollo 13's radio has several
men but each speaks briefly through heavy noise, and both methods say one. The cache version is 2, so a recording
looked at with the old rule is looked at again.

Tests: tests/test_speakers.py ModelRuleTests (made-up prints: two voices with a silhouette of 0.33 are two only
with the model's rule; one voice in two "moods" with a silhouette of 0.21 stays one because its halves sound alike;
diarize takes the rule from the embedder) and RealModelCountTests (the real CAM++ file and the golden files: the
interview found as two speakers with agreement at least 0.9; Janet Lane stays one; skipped when absent).
