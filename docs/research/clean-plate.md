# Remove Object / Clean Plate (plan v2 Phase C)

Written 13 November 2026. Nothing was downloaded for this note (the helper rule: never download a model), and no web
page was read for it: the model facts below are from memory of the projects' published pages and are marked "to
check" until someone who may go online confirms them.

## What works today, without a model (clean_plate.py)

1. **The mask** is the clip's object mask (Picture and Motion > Mask an Object; object_mask.py), stored like a person
   mask: one grey PNG per frame and the record on Clip.subject_mask. A value above 0.1 counts as the object. The mask
   grows by 0.6 % of the picture's longest side (at least 2 px) so the object's fringe goes too, and a feather of the
   same width blends the fill into the picture.
2. **The clean plate.** Every masked pixel is filled from the same place in other frames where the mask is empty:
   the per-pixel median of those samples. The samples come from 2 seconds before and after the frame, at most 20 of
   them (every few frames), read by a second FFmpeg reader that runs ahead, so memory stays near 20 frames.
3. **A moving camera.** Each sample frame is lined up with the current one first: ORB corners outside both masks (on
   the frame shrunk to 640 px), a ratio test, and an OpenCV RANSAC homography (the method tracking.py uses for
   planes). A homography that moves the object's box by less than 0.75 px counts as no camera move. A pair that
   cannot be matched (a flat wall) is used unaligned only when the two frames look the same outside the masks
   (a still camera); otherwise it is skipped. The camera setting is auto (default), static or moving.
4. **The fallback.** Where no sample shows the background (an object that never moves), MI-GAN fills the hole when
   it is installed (below), else OpenCV inpaint (Telea) smooths it in from its edges. The report counts these pixels and names the frames where more than 2 % of
   the mask was invented: "12 % of the masked area had to be invented by smoothing - check those frames (0:03, 0:05)."
5. **Render-and-replace.** The frames are written to a new file next to the source media (Cutroom's data folder
   `clean plates` when that folder is read-only): x264 CRF 14, 4:2:0, with the clip's original sound (AAC 320k). The
   clip switches to it in one undo (command `clip.remove_object`); the mask and the effects that used it (Blur Object,
   Recolour Object, Subject Isolation) are switched off; the original file is only read and stays in the Media Bin.
   Clips at a speed other than 100 % are refused (set the speed afterwards), as for Reverse.
6. **A still** (a picture clip): OpenCV inpaint over a box [x, y, w, h] the owner types; a new PNG beside the picture.

Measured on the test's synthetic clips (tests/test_clean_plate.py, 320 x 180): still camera, mean error inside the
square 0.0 in memory; after the x264 round trip 7.4 against 6.9 away from the square (the codec on a noisy texture;
the fill before encoding is 0.43 against a decoding error of 0.40). Moving camera (3 px a frame): 0.015, with 100 %
of the square within 12 levels; without lining up, 48.

## Static logos

A logo that never moves is better removed by the existing Remove Static Logo effect (FFmpeg delogo over a
rectangle, effects.py), which needs no render. FFmpeg's removelogo (a bitmap mask file) is not used yet.

## The optional models (download-on-request; MI-GAN recorded and run when installed)

| Model | Licence (to check) | Why | Status |
| --- | --- | --- | --- |
| LaMa (big-lama, advimman/lama) | Apache-2.0 | Large holes in stills, good textures | not recorded |
| MI-GAN (Picsart-AI-Research/MI-GAN) | MIT (code: LICENSE; weights: LICENSE-WEIGHTS, MIT, read 14 November 2026) | Small and fast (CPU), 512 px | **recorded 14 November 2026** (below) |

### MI-GAN, recorded on 14 November 2026 (the owner's permission, QUESTIONS/ANSWERED.md section 11)

- File: the authors' pre-converted MI-GAN-512-Places2 ONNX pipeline that the MI-GAN README links,
  `https://huggingface.co/andraniksargsyan/migan/resolve/406830d0fa60666da0071c342ad2fbc8f30c5c64/`
  `migan_pipeline_v2.onnx` (one URL; a fixed revision), stored as `<data>/models/inpaint/migan_512.onnx`.
- Size 28 079 181 bytes; SHA-256 `6f1f3530a1a2324b19752018ce756088b07973cda8d7d890034ace5c8a48c40b` (the same as
  Hugging Face publishes). Licence MIT: the Hugging Face repository's card and LICENSE (MIT, Picsart AI Research)
  and MI-GAN's LICENSE-WEIGHTS file (MIT) - the weights' licence is stated, not only the code's. The weights were
  trained on Places2; the authors release them under MIT.
- In `clean_plate.INPAINT_MODELS["migan"]`; installed on the owner's PC through `clean_plate.download_model(data,
  "migan")` (the same download-and-check code, fed from the copy fetched minutes before through a file:// URL).
  tests/test_clean_plate.py checks the pin, removes a wrong download, and checks the real file when
  `test_media/models/migan_pipeline_v2.onnx` is there (skipped otherwise).
- The graph: `image` [1, 3, H, W] uint8 RGB and `mask` [1, 1, H, W] uint8 (255 = keep, 0 = fill; binary) in,
  `result` [1, 3, H, W] uint8 out; the pipeline crops around the hole, works at 512 px and blends back itself.
  First real run (this 8 GB laptop): a box of 20 % x 20 % of the wall in `test_media/photos/portrait.jpg`
  (1280 x 853) filled seamlessly in 7.3 s (loading 3.4 s); the picture outside the box is unchanged (0.00 levels).
- LaMa is not recorded (about 200 MB; this task kept the downloads under 1 GB).

### The MI-GAN runner (14 November 2026)

`clean_plate.ModelInpainter` runs the pipeline; `model_inpainter()` gives one when `migan_512.onnx` is in
`<data>/models/inpaint/` with its recorded SHA-256 (checked once per version of the file; the ONNX Runtime session is
kept, one model in memory at a time, shared with object_mask) and ONNX Runtime is here. The data folder is
`object_mask.configure(data)`'s, else the open window's; a test or script that sets neither never uses a model.

- A still (`remove_object_image`, `inpaint_still`): the box (grown and feathered as before) is filled by MI-GAN; the
  feathered edge blends it in. The report says "filled by the inpainting model (MI-GAN)". `use_model="migan"` with
  a data folder insists on the model and refuses in plain words when it is missing or cannot start.
- A clip (`remove_object_media`, `fill_frame`): the pixels other frames show are copied as before; only the pixels
  NO frame shows go to MI-GAN (it sees the whole frame with the copied pixels in place) instead of OpenCV Telea.
  A frame with the same hole and the same picture around it as the last model call (at most 2 levels apart: a still
  camera, an object that does not move) gets the last fill again: no new model call and no flicker. The report
  names the method ("migan" or "smoothing").
- Fallback: no model, a model that fails or answers in another shape: OpenCV inpaint (Telea), exactly as before.

Measured on the real photo `test_media/photos/portrait.jpg` (1280 x 853): a box was cut out of the picture, filled
by each method, and compared with the true pixels (mean absolute error in levels 0-255; "detail": the error of the
fine texture, the picture minus its 3 px blur). Nothing outside the box changed with either (0.00 levels).

| Box | Telea error | MI-GAN error | Telea detail | MI-GAN detail | MI-GAN time |
| --- | --- | --- | --- | --- | --- |
| plain wall, top left (20 % x 20 %) | 1.8 | 2.3 | 0.66 | 0.39 | 3.5 s |
| window blinds, top right | 6.2 | 9.2 | 0.58 | 0.53 | 9.6 s |
| wall beside the head | 2.4 | 1.3 | 0.68 | 0.44 | 3.6 s |
| shoulder edge (jacket and wall) | **32.7** | **15.1** | 3.21 | 4.56 | 2.4 s |

On flat wall both are close to the truth (MI-GAN keeps the wall's grain, Telea is smoother); where the hole crosses an
edge, Telea smears an X-shaped blur and MI-GAN continues the jacket and the wall (half the error), with one small
green streak to check by eye; on the blinds MI-GAN draws plausible blinds a little off the true ones. Times on this
8 GB laptop with other jobs running: 2.4-9.6 s a call (loading 3.7 s). tests/test_clean_plate.py InpaintModelTests
(a fake graph: RGB and the 255-keeps mask, the fill used and nothing outside changed, OpenCV inpaint when the model
fails or answers in another shape, only the never-uncovered frames go to the model, the last fill reused on a still
shot, the model only when installed with its checksum) and RealInpaintModelTests (the real file on the portrait: the
wall box under 4 levels, the shoulder box under 25 and better than Telea, nothing outside changed; skipped when
absent).

LaMa is an entry in `clean_plate.INPAINT_MODELS` with an empty URL and SHA-256. Until it is recorded,
`model_status` says "unrecorded", `load_model` and `download_model` refuse in plain words, and Cutroom never fetches
or uses the file. To record one: someone who may go online confirms the licence of the CODE and of the WEIGHTS (the
weights' training data, such as Places2, may carry its own terms), finds an ONNX export with a stable URL, downloads
it once by hand, and writes the URL, the size and the SHA-256 (`checksums.file_sha256`) into the entry. Only MI-GAN
has a runner; LaMa would need its own. ProPainter (non-commercial), MiniMax-Remover (no licence file) and DiffuEraser
(heavy) are not used (docs/research/deep-2026-11-13/03-ai-generation.md).

## The rules

- No people or sacred places are ever generated: the clean plate only copies background the footage itself shows,
  and inpaint only smooths colours in from the edges. A future model is for backgrounds of stills only.
- Nothing is downloaded in tests, and nothing without the owner pressing a button.
