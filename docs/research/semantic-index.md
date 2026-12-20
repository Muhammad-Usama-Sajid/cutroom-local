# Semantic media index and B-roll proposals: the method and the optional picture model

Plan v2 Phase C "Semantic media index and B-roll proposals" (step 18; the deferred "B-roll assembly" row):
semantic_index.py, broll.py, broll_dialog.py. Written 13 November 2026, offline; the model was downloaded,
checked and recorded on 14 November 2026 with the owner's permission (QUESTIONS/ANSWERED.md section 11).

## What Cutroom does without any model (works today)

- Find Shots (Auto Edit > Find Shots..., command `media.search_semantic`) searches the Media Bin's videos and
  pictures and the asset library's images and videos by their names, Media Bin folders, file and folder names, the
  library's tags and provenance notes, and the words spoken in them (the transcript's word timings). Words are
  compared after lower case, Urdu / Arabic spelling variants folded (text_fold.fold_script) and an English plural's
  "s" removed. Scores are at most 0.6 (WORDS_SCALE): a name says less about a picture than the picture itself. The
  result says "Install the picture model for search by what is seen".
- Propose B-roll (Auto Edit > Propose B-roll..., command `broll.propose`) takes the talk's anchor words (spoken
  words longer than 3 letters, not in the stop list, the first time each is said, plus the planner's topics when
  given) and offers only name or tag matches (score 0.45 or more), never a spoken word alone.

## With the picture model

- Each media file's shots come from the shot detector (VisionStore.shots, the same FFmpeg scene filter as
  planner.scene_changes); a shot longer than 20 s is looked at in equal parts; the middle frame of each shot gives
  one vector. Vectors are normalised, so a dot product is the cosine; a NumPy matrix product searches them (no
  FAISS: a project has thousands of shots, not millions).
- Cached in `<data>/cache/semantic/<model>/v1-<file hash>.npz` (vision.content_key: the file's size and its first
  and last MiB), so a renamed or copied file keeps its index and a changed one is indexed again.
- A search never runs FFmpeg or the model on new files: Find Shots > Index Pictures does that once, in the
  background. Files not indexed yet are searched by words, and the note says so.
- The cautious bar for B-roll (broll.threshold): an anchor's best shot must be at least the model's floor AND stand
  the model's margin above the median score of all shots for that anchor (SigLIP 2: floor 0.07, margin 0.055,
  measured below; a model without a margin: 3 robust spreads, 1.4826 x the median absolute deviation, at least 0.02). "Similar" is not enough: similarity scores cannot tell "found" from "nothing there", so a shot must
  stand out from the rest. Then: at most 12 proposals, at least 6 s of talk between two, one use per shot.

## The rules every proposal follows (docs/DECISIONS.md R07, R15, Q14, X1, 27)

- Never over a protected part: any clip's Protected Source Ranges (and the Auto Edit plan's own) on the timeline;
  an anchor inside one is dropped, an insert ends before the next one starts, and broll.apply refuses an insert
  that would cover one.
- Sound off: every insert's own sound is off (`Clip.sound = False`), so B-roll never brings music or noise.
- Only after the owner ticks it: nothing starts ticked; broll.apply is owner-only (auto_plan.NOT_FOR_MODELS) and
  records `"approved": "owner"`.
- Each insert is recorded in `Project.broll_inserts` (schema 18): the clip, anchor word, time, length, source or
  library asset, name, licence, credit, score, method and sequence. `broll.inserts_report(project)` lists the ones
  still on the timeline for an export's credits or a report.

## The optional model (download on request only)

Wanted: Apache-2.0 or MIT, an ONNX export, multilingual text.

- Chosen (semantic_index.MODELS["siglip2-base-224"]): Google SigLIP 2 base, patch 16, 224 px
  (google/siglip2-base-patch16-224), licence Apache-2.0 (read on the model card on 14 November 2026: "license:
  apache-2.0"); its text side uses the Gemma tokenizer, which covers Urdu, Arabic, Hindi and English. The ONNX
  export: `onnx-community/siglip2-base-patch16-224-ONNX` (transformers.js layout; its card names no licence of its
  own: it is a conversion of the Apache-2.0 weights, which that licence allows), pinned to revision
  `ba1f3b0843f24bc5417d38e19c37b287d719b2f4`.
- Possible later: SigLIP 2 at 256 or 384 px (sharper, slower); a CLIP model (MIT licence code, but its weights'
  terms differ per release - check before use; English only).

### The recorded files (14 November 2026)

Each file was downloaded once from
`https://huggingface.co/onnx-community/siglip2-base-patch16-224-ONNX/resolve/`
`ba1f3b0843f24bc5417d38e19c37b287d719b2f4/<file>` (one URL);
its SHA-256 equals the one Hugging Face publishes for it (the Git LFS id).

| Part | File | Bytes | SHA-256 |
| --- | --- | --- | --- |
| vision | `onnx/vision_model_quantized.onnx` (uint8) | 94 553 333 | `5f2b401c1a4fc095702a5d45348e17ad46c4f87064085365b43c6e8eaa5c0070` |
| text | `onnx/text_model_quantized.onnx` (int8) | 283 438 275 | `3a0603d3a00c05a80a6ded4743c16aaac7b1e62cdcc7e362e7ce418659b96400` |
| tokenizer | `tokenizer.json` | 34 363 039 | `cb9140fae3ac5122c972d37adf83e1248471a38147ad76f8215c8872c6fd8322` |

412 MB in all (the full-precision graphs are 372 MB and 1.13 GB; the 8-bit ones are chosen for the 8 GB laptop).
The numbers are in `semantic_index.MODELS`; the files were installed on the owner's PC through
`semantic_index.download_model(data, agreed=True)` (the module checks every file again; a wrong one is removed and
never used: tests/test_semantic_index.py, which also checks the real files and one picture through the real vision
graph when `test_media/models/siglip2-base-224/` holds them, and skips otherwise).

Search by text also needs the `tokenizers` package (Apache-2.0, Hugging Face): `tokenizers==0.23.3` is in
requirements-optional.txt and in .venv since 14 November 2026. Its wheel lists `huggingface-hub` as a dependency;
Cutroom only uses `Tokenizer.from_file`, which works without it (installed with `--no-deps`). Without the package
the model still works for "find shots that look like this picture"; text queries use the words search, with a note.

Checked against the real files: the picture input is `pixel_values` [N, 3, 224, 224] (values -1..1, mean 0.5,
spread 0.5, as preprocessor_config.json says); the text input is `input_ids` [N, length] int64; both graphs give
`last_hidden_state` and `pooler_output` [N, 768], and Cutroom uses `pooler_output`. The tokenizer adds no start
token and one end token (id 1); padding is id 0 to 64 (tokenizer_config.json: add_bos_token false, add_eos_token
true, max_length 64, do_lower_case true). "a mosque at night" becomes [235250, 67042, 696, 3354, 1, 0, ...].

### First real run (14 November 2026, this 8 GB laptop, other jobs running)

One frame (at 3 s) of each of the 8 golden B-roll clips (`test_media/golden/broll/*.mp4`) and 7 queries:

| Query | Best picture (cosine) | Second (cosine) |
| --- | --- | --- |
| a mosque at night | mosque during the night (0.100) | ancient mosque (0.081) |
| a waterfall in a forest | waterfall in forest (0.128) | book (0.050) |
| someone typing on a laptop | typing on a laptop (0.131) | book (0.056) |
| a busy city street | mosque in London (0.090) - wrong | mosque in Turkey (0.088) |
| a book | book being leafed through (0.094) | typing on a laptop (0.071) |
| مسجد (Urdu / Arabic: mosque) | ancient mosque (0.129) | mosque in Turkey (0.096) |
| पानी का झरना (Hindi: waterfall) | waterfall in forest (0.108) | book (0.050) |

Six of seven right, the Urdu and Hindi queries too. Times: loading both graphs 58 s (the PC was short of memory
and paging; expect much less on a quiet PC), 1.5 s a picture, 1 s a query. Right answers scored 0.090-0.131 and
wrong best-or-second answers 0.050-0.096, so the first floor (0.10) was too high.

### The B-roll bar, measured (14 November 2026)

broll.threshold decides whether an anchor word's best shot is offered: at least the model's floor AND well above
the median score of all the shots for that word. Measured with the real SigLIP 2 files (test_media/models) on
24 frames - the 8 golden B-roll frames above plus one frame each of 15 other golden videos (Hajj tawaf, a mosque
interior at the adhan, a recitation, waves, palm trees at sunset, astronauts, a lecture slide of a galaxy, a web page,
cartoon animals, Sintel, incense smoke, a NASA dome, two talking heads) and the portrait photo - and 78 queries: 17
phrases, 26 single anchor words with a right picture (as broll.anchors gives them: "mosque", "laptop", "kaaba",
"ocean"..., 6 of them in Urdu), and 35 talk words that no picture shows ("patience", "knowledge", "camel", "football",
"علم", "صبر", "بچے", "ज्ञान"...). A query counts as right when its best shot passes the bar and is a right picture,
and as wrong when its best shot passes the bar and is not an acceptable picture (another mosque for "a mosque at
night" is acceptable, not right).

| Bar | 8 B-roll frames (20 queries have a right picture) | 24 frames (42 have one) |
| --- | --- | --- |
| before: floor 0.10, median + 3 robust spreads (at least 0.02 each) | 3 right, 0 wrong | 23 right, 0 wrong |
| floor 0.07, median + 3 robust spreads | 3 right, 0 wrong | 24 right, 0 wrong |
| floor 0.07, median + 2.5 robust spreads | 11 right, 0 wrong | 27 right, 1 wrong |
| floor 0.07, median + 0.045 | 16 right, 2 wrong | 31 right, 2 wrong |
| floor 0.07, median + 0.050 | 16 right, 0 wrong | 28 right, 1 wrong ("doctor" -> the old man in a suit) |
| **floor 0.07, median + 0.055 (chosen)** | **11 right, 0 wrong** | **28 right, 0 wrong** |
| floor 0.07, median + 0.060 | 8 right, 0 wrong | 25 right, 0 wrong |

Why a fixed margin and not the spread rule: SigLIP's cosines are small (right answers 0.07-0.14), and when several of
few pictures are right (four mosques among eight frames) the median absolute deviation grows, so the spread rule
refused even the right picture ("a mosque at night": its bar was 0.20). The floor matters little once the margin is
there (floors 0.06-0.08 give the same counts); it keeps a word whose median is near zero from passing on a weak
score. The talk words that show nothing reached at most 0.094 (Urdu words have higher medians, 0.06-0.077, so the
margin above the median is what stops them). Chosen: `MODELS["siglip2-base-224"]["floor"] = 0.07` and
`["margin"] = 0.055`; ModelEmbedder carries both and broll.threshold uses the margin when the model gives one (other
embedders keep median + Z_MIN robust spreads). Fewer proposals than right answers is on purpose: a missing insert costs
nothing, a wrong one costs the owner's trust. tests/test_broll.py checks the bar's arithmetic and that propose obeys
the embedder's margin; tests/test_semantic_index.py RealModelBarTests runs the real files on the 8 golden B-roll
frames ("typing", "laptop", "waterfall", "آبشار" pass on the right picture; "camel", "football", "family",
"patience" do not; skipped when the files are absent).

## Not yet

- Index Pictures runs only from the Find Shots window; a project's media is not indexed after an import by itself.
- An export's credits do not read Project.broll_inserts yet (the report function is there).
- Anchor words are single words (and the planner's topics); no noun detection, no phrases from the transcript.
