# Person masks: the models, the edge refinement and the sizes (plan v2 B6, section 6.5 rows 1-2)

Written 13 November 2026; the landscape model was downloaded, checked and recorded on 14 November 2026 with the
owner's permission (QUESTIONS/ANSWERED.md section 11). Numbers marked "from the card" come from the published
model card.

## The models

| | Portrait (square) model - installed when the owner pressed Download | Landscape model - recorded and installed 14 November 2026 |
| --- | --- | --- |
| File | `selfie_segmenter.tflite` | `selfie_segmenter_landscape.tflite` |
| Source | MediaPipe Image Segmenter, selfie segmenter, float16 version 1: `https://storage.googleapis.com/mediapipe-models/image_segmenter/selfie_segmenter/float16/1/selfie_segmenter.tflite` | Same model card, the landscape variant, float16 version 1: `https://storage.googleapis.com/mediapipe-models/image_segmenter/selfie_segmenter_landscape/float16/1/selfie_segmenter_landscape.tflite` |
| Licence | Apache-2.0 (Google, MediaPipe models) | Apache-2.0 (the model card "Model Card MediaPipe Selfie Segmentation.pdf", read 14 November 2026: "Licensed under Apache License, Version 2.0"; it covers both models) |
| Input | 256 x 256 RGB, 0..1 | 256 x 144 RGB, 0..1 (made for 16:9 pictures: a video call, a talk) - from the card |
| Output | One sigmoid confidence per input pixel (the person) | The same (from the card) |
| Size | 249 KB (MODEL_MIN_BYTES 100 000 guards against an HTML error page) | 250 177 bytes (`LANDSCAPE_MODEL_SIZE`; Google's own MD5 header `880c84cde97f80aa20d1b09d09c20113` matched) |
| SHA-256 | `191ac9529ae506ee0beefa6b2c945a172dab9d07d1e802a290a4e4038226658b` (pinned in subject_isolation.MODEL_SHA256; checksums.file_sha256 checks every download) | `490e9ea734313e0de10fa0cd9e3c6133e36ea4db2b7a49bde9ef019f72796b8e` (pinned in subject_isolation.LANDSCAPE_MODEL_SHA256, the owner's permission of 14 November 2026, QUESTIONS/ANSWERED.md section 11) |

Why the landscape model matters: a 16:9 talk letterboxed into 256 x 256 uses 256 x 144 of the input, so the
model sees the speaker at the same detail as the landscape model's own input - but the landscape model was trained
on that framing, and MediaPipe's card reports better masks for it on video calls and talks (from the card). The
other candidate, OpenCV Zoo's PP-HumanSeg (`human_segmentation_pphumanseg_2023mar.onnx`, Apache-2.0, 1.5 MB,
192 x 192), lost half the face on the owner's portrait photo in the 5 November test, so it stays out.

## How the loader works (subject_isolation.py)

- `model_for(data_dir, width, height)`: a clip wider than it is tall uses the landscape model when the file is on
  this PC (`<data>/models/mediapipe/selfie_segmenter_landscape.tflite`, or `CUTROOM_SEGMENT_MODEL_LANDSCAPE`);
  otherwise the portrait model, as before. `_Segmenter` letterboxes the frame into 256 x 144 for the landscape
  file (by its file name) and 256 x 256 for the square one.
- `download_landscape_model(data_dir)`: the same download-on-request flow as the portrait model (the owner presses
  the button; the file goes to a temporary name; its size and SHA-256 are checked; a wrong file is removed) - but
  while `LANDSCAPE_MODEL_SHA256` is empty it refuses in plain words and nothing is fetched. The Isolate Subject
  dialog shows the download button only once the checksum is recorded.
- Recorded 14 November 2026: the file was fetched once from the pinned URL (version 1, not "latest"), its size and
  SHA-256 written into `subject_isolation.LANDSCAPE_MODEL_SIZE` / `LANDSCAPE_MODEL_SHA256` and the table above,
  and then installed on the owner's PC through `download_landscape_model` itself (1.2 s). A file with any other
  checksum is removed, never used (tests/test_masks_edges.py; the real file's check runs when
  `test_media/models/selfie_segmenter_landscape.tflite` is there and is skipped otherwise). A file put into the
  model folder by hand is still used at once, without the checksum, as before.
- First real run (14 November 2026, this 8 GB laptop): 3 s of `talking_head/nasa_behnken_demo2_mission_720p.mp4`
  (1280 x 720, 30 fps, 90 frames, 640 x 360 masks with the guided edges): `model_for` chose the landscape file;
  205 ms a frame for the whole job (decode, model, refinement, PNG), the square model 194 ms. The person covers
  17.7 % of the picture (square model 17.9 %); the landscape model's first two frames covered less (5 % and 13 %)
  before it settled at 17.5-18.5 %. A side-by-side look on more talks is still to do before calling it better.

## The edge refinement (row 1) and the stability (row 2)

The model answers at 256 px; scaled to the working size its edge is soft (about 6-10 px wide at 640 px) and a
little off the picture's real edge. `refine_mask` runs a guided filter (He, Sun, Tang 2010; grey guide = the
frame's luma, radius = longest side / 80 = 8 px at 640, eps 0.002) on the probability: the mask becomes, in each
window, a linear function of the frame, so it takes the frame's own edge (hair against a wall, a shoulder
against a window) and stays smooth inside flat areas. OpenCV's `ximgproc.guidedFilter` is not in this build
(opencv-python-headless 5.0.0 has no contrib modules), so the filter is five box filters in NumPy / cv2.boxFilter.
Measured in tests/test_masks_edges.py on a synthetic 640 x 360 picture (a sharp disc with +-18 levels of noise on
both sides, the model's mask a copy blurred by 6 px): on the stored masks (after the smoothstep that tightens the
edge) the soft edge's 10-90 % width on the disc's middle row goes from 8 px to 0-1 px, and the mean error against
the true disc from 0.0039 to 0.0002 (a twentieth); with the model's mask put 3 px off the picture's edge, the
refined edge comes back within 1 px of it and the mean error drops from 0.0062 to 0.0015. The radius and eps were
chosen on those scenes (radius 4 left 4-10 px; eps 0.01 was a little worse; blurring the guide first was worse).

Masks are stored at 640 px on the longest side by default (`WORKING_SIZE`; the Isolate Subject dialog offers
320 / 640 / 720, `CUTROOM_MASK_SIZE` overrides). A 1920 x 1080 clip gives 640 x 360 masks (320 x 180 before):
four times the pixels, so hair and shoulders are sharp at 1080p. Older 320 px masks keep working: the record in
the project carries the mask's size, and MASK_VERSION 2 gives new runs new folders (old ones go with the pruning).

Edge stability: the centred 3-tap temporal blend (no lag) can widen to 5 or 7 taps (`stability` 0 / 1 / 2 in
the dialog; binomial weights), for footage where the mask's edge flickers. At the ends of a clip the missing
neighbours are the edge mask itself, so the first and last frames keep their shape.

## Cost on this PC (estimates, 8 GB laptop)

The guided filter at 640 x 360 is about 2-4 ms a frame (five box filters on float32), the model stays 37-53 ms
a frame: the refinement adds under a tenth. At 720 (720 x 405) the PNG writes grow by a quarter. The dialog's
time estimate still counts 0.05 s a frame.
