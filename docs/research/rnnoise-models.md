# RNNoise model files for "Voice denoise" (FFmpeg arnndn)

Written 13 November 2026 for plan version 2, item B3 (section 6.3, "A real de-esser; a Voice denoise (RNNoise)
option; Even out speakers"). Nothing was downloaded: the facts below come from the repositories' pages and the
GitHub API's file listings (names, sizes and checksums only).

## What FFmpeg needs

FFmpeg 9's `arnndn` filter (af_arnndn.c) always needs a model file, given with `m=` (or `model=`). It reads the
**text format of rnnoise-nu**: the first line is `rnnoise-nu model file version 1`, then six layers (input dense,
three GRUs, two output dense layers) as whole numbers. The filter checks the layer sizes (42 input features, 22
output bands, 1 voice-activity output) and refuses anything else. It works at 48 kHz (FFmpeg converts the sound to
48 kHz and back by itself). `mix` (-1 to 1, default 1) sets how much of the cleaned sound is heard; Cutroom's
"Voice denoise" number is `mix` in per cent.

The newer Xiph RNNoise 0.2 keeps its weights inside the C code and has a different file format: those weights are
**not** an arnndn model. Only the files below work with FFmpeg's filter.

## The model files that exist

There are six. Five come from Gregor Richards' rnnoise-models (2018); the sixth, `std.rnnn`, is the model that came
with Xiph's RNNoise, converted to the same text format. FFmpeg developer Paul B Mahol collected all six in one
repository for arnndn.

| File | Full name (rnnoise-models folder) | Made for (signal / noise) | Size (bytes) | Git blob SHA-1 |
| --- | --- | --- | --- | --- |
| `std.rnnn` | Xiph RNNoise's own model ("orig" in the table of rnnoise-models) | speech / general noise | 302 903 | `2c940d14b54486e50cdd188232a3f1cb75ec6af7` |
| `sh.rnnn` | somnolent-hogwash-2018-09-01 | speech / recording noise (fans, air conditioning, computers) | 297 646 | `f86e9efd3d78ec91b2d18cfd2262fe991fcb1d35` |
| `bd.rnnn` | beguiling-drafter-2018-08-30 | voice, with laughter and coughs / recording noise | 299 693 | `0173a18664f5905dbdc4543d3528741fb32cd69f` |
| `cb.rnnn` | conjoined-burgers-2018-08-28 | general sound / recording noise | 299 741 | `bcbf6b56746dc6547751a960f1fec74735f33e02` |
| `lq.rnnn` | leavened-quisling-2018-08-31 | voice / general noise | 297 041 | `6087b2b22f3ababb66c857bc6cdb8b665090096f` |
| `mp.rnnn` | marathon-prescription-2018-08-29 | general sound / general noise | 296 861 | `bb6c3d41e1a3ff3bc3f5f2af0e544600ff2abd42` |

Where they are:

- https://github.com/richardpl/arnndn-models - all six at the top level (last commit 0fda24c, 4 December 2020).
  Its README: "This are model files to be used with FFmpeg arnndn filter. std.rnnn is one originally bundled with
  Xiph RNNoise implementation. others are created by Gregor Richards."
- https://github.com/GregorR/rnnoise-models - the five 2018 models, each in its own folder with `info.txt` (what
  it was trained on) and the training weights.

**About the checksums.** The SHA-1 values are Git's blob checksums from the GitHub API (13 November 2026); the same
five values appear in both repositories, so the files are identical there. A downloaded file is checked with
`git hash-object bd.rnnn` (prints the same SHA-1 when the file is right). No SHA-256 is published anywhere; once the
owner has a file, Cutroom can record its SHA-256 (`certutil -hashfile std.rnnn SHA256`) next to it.

## Licences

| File | Licence | Can Cutroom (GPL-3.0-or-later) ship it? |
| --- | --- | --- |
| `std.rnnn` | Part of Xiph RNNoise: BSD-3-Clause (Copyright 2017 Mozilla, 2007-2017 Jean-Marc Valin, 2005-2017 Xiph.Org Foundation, 2003-2004 Mark Borgerding). Trained by Xiph on its own and contributed recordings. | Yes. BSD-3-Clause is compatible with GPL-3.0; the installer must carry the BSD notice (the three copyright lines and the licence text). |
| `sh`, `bd`, `cb`, `lq`, `mp` `.rnnn` | No licence file. The README says: "With the exception of the tools/ directory and this file, none of this work is creative and thus none of it is subject to copyright." | Probably, but it is not a licence. The author's statement is that the weights carry no copyright. They were trained on LibriVox readings (public domain), the McGill TSP speech data, Xiph's crowd-sourced noise samples and, for `bd` and `cb`, laughs and coughs from freesound.org (each sound has its own Creative Commons licence). Whether trained weights carry the training data's licence is not settled. |

## Shipped (14 November 2026, the owner's decision 56)

`std.rnnn` now ships in `resources/models/rnnoise/` with Xiph RNNoise's licence text (`LICENSE-RNNoise.txt`, the
COPYING file of github.com/xiph/rnnoise). Downloaded from github.com/richardpl/arnndn-models (master) and checked:

| File | Size (bytes) | Git blob SHA-1 (matches the table above) | SHA-256 |
| --- | --- | --- | --- |
| `std.rnnn` | 302 903 | `2c940d14b54486e50cdd188232a3f1cb75ec6af7` | `6b8943dc4a9b6b24425873992a44f29c0577503276456af46a8854774faeb294` |
| `LICENSE-RNNoise.txt` | - | `01ea4b1a2ac025fd9daa73a031b06c01fc57ed81` | `e2f59ff41d9d03adc3dcf3deff170f8c8cf4a6eb4a9b174762a7656d23200ffa` |

Voice denoise uses it when no model file was chosen (`audio_cleanup.MODEL_FOLDER`, `SHIPPED_MODEL_SHA256`); a file
chosen with Model File... (for example `sh.rnnn`) still comes first. The installer bundles the whole resources folder.

## Recommendation (13 November, before the decision)

- **Ship nothing until the owner decides** (this task did not bundle a file). Cutroom already looks in
  `resources/rnnoise/` for a `.rnnn` file (now `resources/models/rnnoise/`), so shipping a model needs only the file
  and its licence notice.
- If one is shipped: `std.rnnn`, because it has a clear BSD-3-Clause licence. Add Xiph's licence text to the
  installer's third-party notices.
- For the owner's own talks (one speaker, fans or air conditioning in the room), `sh.rnnn` was made for exactly
  that and is a good first choice to try. The owner downloads it himself and picks it with **Sound panel > Repair >
  Model File...**.
- Before shipping any file, record its SHA-256 in this document and in the installer's notices.

## How Cutroom uses it

- `audio_cleanup.LIMITS["voice_denoise"]` (0-100 %, 0 = off) is kept on the clip like every cleanup value.
- `audio_cleanup.rnnoise_model()` finds the model: the file the owner chose (`set_rnnoise_model`, kept for this run
  in the environment variable `CUTROOM_RNNOISE_MODEL`, so a render started from Cutroom uses it too), else the first
  `*.rnnn` in `resources/models/rnnoise/` (the shipped `std.rnnn`).
- `check_rnnoise_model()` refuses a file that is missing, does not end in `.rnnn`, does not start with
  `rnnoise-nu model file version 1`, or does not load in FFmpeg (a 50 ms test run).
- With no model at all (the shipped one removed), Voice denoise stays on the clip but adds nothing to the sound, and
  the Sound panel says so plainly (audio_cleanup.NO_MODEL).
- The tests never download anything: they write a tiny model of the right shape themselves (all weights zero, the
  band gains fixed by the output bias), which proves the filter runs with the chosen file.
