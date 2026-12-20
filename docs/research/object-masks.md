# Object masks: click any object, follow it (plan v2 Phase C "Object Mask")

Written 13 November 2026. Nothing was downloaded for this note (the helper rule: never download a model), and no
web page was read for it: the model facts below are from memory of the projects' published pages and are marked
"to check" until someone who may go online confirms them.

## What works today, without a model (object_mask.py)

1. **The seed.** The owner clicks the object on the Program monitor at the playhead, or drags a box around it
   (Picture and Motion > Mask an Object...). A click grows a box: a flood fill of the colour around the click
   (tolerance 28 per channel, on a 5 x 5 blurred frame) plus a 20 % margin; a fill that is a speck or more than half
   the picture gives a box of a quarter of the picture instead. OpenCV GrabCut (4 iterations) then cuts the object
   out of that box; the click itself is marked as surely the object, the filled region as likely the object.
2. **Between key frames** the mask is carried by motion tracking of the object's own pixels: a masked colour
   template match (TM_SQDIFF with the mask, so the background does not count), first on the object shrunk to 48 px
   over a wide reach, then at full size within a few pixels. Lucas-Kanade on grey corners (the method of
   tracking.track_region) was tried first and failed on the test clip: a red square on a background of the same
   grey did not move at all. tracking.track_region itself is not called: it reads its own file, cannot go backwards
   and follows a box, not a mask.
3. **Key frames** (every 5 frames by default; 1, 2, 3, 5, 10 or 15 in the dialog): GrabCut runs again inside the
   tracked box, seeded from the carried mask (eroded core likely object, a ring around it likely background), so the
   shape follows an object that turns or grows.
4. **Clean, steady edges**: each mask is refined against its own frame by subject_isolation's guided filter, then
   the centred 3 / 5 / 7-frame blend and the smoothstep, exactly as a person mask.
5. **Storage**: the same as a person mask - one grey PNG per frame under `<data>/masks/mask-<key>/`, the same
   six-key record on Clip.subject_mask - so the Subject Isolation effect, Text Behind, its coverage check and the
   pruning read it unchanged. The folder also holds `object.json`: kind "object", the seeds, the key-frame setting,
   a quality figure per key frame (`changed`: how much GrabCut changed the carried mask, 0-1; `confidence`: the
   tracking match, 0-1; `colour`: the colour distance from the seed) and the times where the object was lost.
6. **Lost**: on a key frame the object is lost when its mask is smaller than a quarter of the seed's, or its colours
   differ too much from the seed's (Bhattacharyya distance above 0.6), or the tracking found nearly nothing while the
   mask changed by half; between key frames, when the carried mask has mostly left the picture. From there the mask
   is empty, and the status bar says "The object was lost at 0:12 - add a point there."
   **Add a Point to the Object Mask** keeps the earlier seeds and adds the click at the playhead: from its frame on,
   the mask starts again from it.
7. **The part before the first click** is followed backwards, 90 frames at a time (the frames are read again for
   each chunk, so memory stays small on the 8 GB laptop).

Effects that use the mask: Subject Isolation (keep the object; blur, dim or remove what is around it), **Blur
Object** (blur only inside: a face, a number plate) and **Recolour Object** (hue and saturation inside). Both new
effects run before the clip's other effects, like Subject Isolation, so Transform / Crop move the mask with the
picture.

Measured on the test clip (320 x 180, 15 fps, a 48 px square): the mask's IoU with the square is 0.92-0.98 on every
frame while it is in view; it is reported lost 0.3 s after it starts to leave the picture.

Known limits: an object of the same colours as its background, or one hidden behind another object, is lost (add a
point where it comes back); fast motion beyond about 60 % of the object's size per frame is not followed.

### Version 2 (18-20 November 2026): the owner's "the object tracking is completely useless"

His clip IMG_7232.MOV (55 s, iPhone, vertical; a man in a white turban talking and gesturing), mask.object at x 0.5,
y 0.45 at 2 s, every 3 frames, "subject": the mask was only his face for 10 s, ran over the whole width at 12-18 s
and was empty from 20 s to the end, so the whole picture was blurred for 35 s. Measured again here (frames at
30 fps, 360 x 640; EfficientSAM-Ti cut the click), the causes were:

1. **The key-frame cut grew without end.** Each GrabCut learned its colour models again from the carried mask - its
   own last guess - with a 30 % ring around it, so every cut that took in a few background pixels learned the
   background's colours and took in more: 8 % of the picture at 2 s, 15 % at 11 s, 29 % at 20 s, 59 % from 21 s
   (with lines along the wall's panels). On the owner's run the same growth went over the wall, the colour check
   then called it lost, and lost meant **empty for the rest of the clip** (no search, no way back).
2. **A click on the face is the face.** The model's best-rated mask for a click on the face is the face (8 %); the
   whole man is its least-rated one. For "keep the subject" the person model (MediaPipe, 56-63 % on these clips,
   steady) is the right mask.
3. **The colour check was brittle.** A one-coloured object's hue-saturation histogram sits in one or two bins, so a
   slight change of shade jumped its distance from 0.2 to 0.9 ("lost").
4. **Slow**: GrabCut with four learning passes on every third frame over a growing box: about 18 minutes for a
   minute of video.

What object_mask.py does now (OBJECT_VERSION 2, so older folders are not reused):
- The key-frame cut uses colour models learned once from a cut it trusts (the click's, then each cut it kept: the
  object from the mask, the background from a band around it with a gap, so the pixels just outside the edge teach
  neither) and frozen (`GC_EVAL_FREEZE_MODEL`, one pass). A new cut is kept only when it overlaps the carried mask
  (IoU >= 0.6) and its area is 0.75-1.33 times the carried mask's; otherwise the carried mask goes on.
- Histograms are spread over neighbouring bins (hue wraps), and the reference look follows slowly (70 / 30) only
  from cuts it kept, so a lighting or colour change is followed.
- **Lost is never empty.** Lost (the match failed for a whole key-frame stretch, or the colours are no longer the
  object's): the last good mask keeps moving with the track; every key frame the object is looked for where the
  mask is, then over the whole picture (a masked colour match of its last good look at 80 / 100 / 125 % size, then
  a colour check); found, it is followed again. Only a mask that moved out of the picture (or is half out at the edge
  while the match fails) is empty. object.json has `lost_ms`, `lost_spans_ms` ([from, to] in ms) and the key frames'
  `found` / `kept` marks; the warning text is unchanged.
- **"Keep the subject" on a person**: mask_object with effect "subject" asks track_object for `whole_person`; when
  the person model is in the data folder (`person_segmenter`, the landscape one for wide pictures) and at least
  60 % of the clicked object is on the person, every frame's mask is the person model's mask of that person (the
  parts that overlap the person followed so far, and the parts within 3 % of the picture of those - a hand, the body
  split off at the neck; another person further away is left out). A frame where the model finds nothing there keeps
  the last mask (lost, never empty). Its key names the person model, so it has its own folder; object.json
  `follow_methods` says "person" or "object" per seed.

Measured on 20 November 2026 (this PC, 30 fps, 360 x 640 masks, every 3 frames, EfficientSAM-Ti cuts the click;
other jobs were running, so the speeds are rough; "person" is MediaPipe's square person model on the same frames,
54-63 % of the picture, 22 % for a moment at the end of IMG_7230):

| Clip, click | Way | Cover of the picture (per second) | Empty frames | IoU with the person mask | Seconds per minute |
| --- | --- | --- | --- | --- | --- |
| IMG_7232, (0.5, 0.45) at 2 s | before | 9 % (face) growing to 29 % at 20 s, then 59 % with wall lines | 0 here (the owner's run: empty from 20 s) | 0.16 → 0.88 | 1081 |
| | now, object ("blur the object") | 9-12 %, the face all through | 0 | 0.16-0.20 (the face) | 497 |
| | now, "keep the subject" | 56-63 % | 0 | 1.00 (min 1.00) | 311 |
| IMG_7233, (0.5, 0.56) at 1 s | before | 13-25 %, lost at 46.6 s, then **empty** | 324 (the last 11 s) | - | 1213 |
| | now, object | 12-14 % | 1 (the last frame FFmpeg did not deliver; fixed after this run: it holds the last mask) | 0.20-0.22 | 532 |
| | now, "keep the subject" | 51-63 % | 1 (the same last frame) | 1.00 (min 0.91) | 361 |
| IMG_7230, (0.55, 0.47) at 1 s | before | 9-10 % (face only; the whole man blurred around it) | 0 | - | 697 |
| | now, object | 8-10 % | 0 | 0.16 | 297 |
| | now, "keep the subject" | 28-61 % (it follows the person model's own dip) | 0 | 1.00 (min 0.79) | 265 |

The person way is "lost" only at the last 0.1 s of IMG_7230, where the person model found nobody; the last mask is
kept there and the place is named in object.json.

## The optional promptable model (download on request only)

The plan's design came from SAM 2 / EdgeTAM ("segment key frames, track between"). A promptable model would make
the seed better on objects without a clear colour edge. object_mask.PROMPT_MODELS lists the candidates; an entry
whose SHA-256 is empty is never fetched or used (`download_model` and `load_model` refuse in plain words), and a
file whose checksum differs is never used. EfficientSAM-Ti has a runner (below, 14 November 2026); the others
have none.

| Candidate | Source (to check) | Licence (to check) | Size (to check) | SHA-256 |
| --- | --- | --- | --- | --- |
| EfficientSAM-S (ONNX export) | github.com/yformer/EfficientSAM | Apache-2.0 | about 100 MB | not recorded |
| **EfficientSAM-Ti** (single ONNX graph, `efficientsam_ti`) | `weights/efficient_sam_vitt.onnx` at commit `d525f622e6f640acf5a0fc37c7ca1f243da5bde0` | Apache-2.0 (the repository's LICENSE) | 41 365 520 bytes | `143c3198a7b2a15f23c21cdb723432fb3fbcdbabbdad3483cf3babd8b95c1397` |
| MobileSAM (ONNX encoder + decoder) | github.com/ChaoningZhang/MobileSAM | Apache-2.0 | about 40 MB | not recorded |
| EdgeTAM | github.com/facebookresearch/EdgeTAM | Apache-2.0 | about 50 MB | not recorded |
| SAM 2.1 tiny | github.com/facebookresearch/sam2 | Apache-2.0 | about 150 MB | not recorded |

The plan measured about 5 s a frame for SAM-class models on this CPU, which is why a model would only seed key
frames and the tracking above fills in between.

### Recorded on 14 November 2026 (the owner's permission, QUESTIONS/ANSWERED.md section 11)

EfficientSAM-Ti is recorded in `object_mask.PROMPT_MODELS["efficientsam_ti"]`: URL
`https://raw.githubusercontent.com/yformer/EfficientSAM/d525f622e6f640acf5a0fc37c7ca1f243da5bde0/weights/`
`efficient_sam_vitt.onnx` (one URL; a fixed commit), licence Apache-2.0 (GitHub reports the repository's licence
as Apache-2.0; the weights are files of that repository), size and SHA-256 in the table. EfficientSAM-S was not
recorded: the repository has only a zipped PyTorch file for it (98 MB), no ONNX. MobileSAM was not recorded: its
ONNX export is two graphs (encoder and decoder) and an entry holds one file. The file was installed on the owner's
PC through `object_mask.download_model(data, "efficientsam_ti")` (the same download-and-check code; the bytes came
from the copy fetched minutes before, through a file:// URL, so the 41 MB were not downloaded twice).
tests/test_object_mask.py checks the pin, removes a wrong download, and checks the real file when
`test_media/models/efficient_sam_vitt.onnx` is there (skipped otherwise). The function defaults still name
`efficientsam_s`, so nothing in the interface changes.

The graph: inputs `batched_images` [1, 3, H, W] float RGB 0..1 (any size), `batched_point_coords` [1, 1, N, 2]
(pixels), `batched_point_labels` [1, 1, N] (1 = object, 0 = background); outputs `output_masks` [1, 1, 3, H, W]
(logits at the picture's size; > 0 is the object) and `iou_predictions` [1, 1, 3] (pick the best of three). First
real run (this 8 GB laptop): one click on a hand in a 640 x 360 frame of the golden B-roll clip
`mixkit_1781_typing_on_a_laptop_1080p.mp4` gave both hands with clean finger edges (16.8 % of the picture,
predicted IoU 0.85) in 9.7 s (loading 6.2 s). So the model can seed key frames only, as planned.

### The runner (14 November 2026)

`object_mask.PromptSegmenter` runs EfficientSAM-Ti; `prompt_segmenter()` gives one when the file is in
`<data>/models/object-mask/` with its recorded SHA-256 (checked once per version of the file; the ONNX Runtime
session is kept, one model in memory at a time) and ONNX Runtime is here. The data folder is
`object_mask.configure(data)`'s, else the open window's (main_window holds `ai_local`'s install folder at
`<data>/ai`); a test or script that sets neither never uses a model and never reads the owner's folder.

- What it does: on the CLICKED frames only (each seed of `track_object`, and `mask_from_click`, so the still
  cut-out of subject_isolation too) the model cuts the object out instead of GrabCut. The frame is shrunk to at most
  1024 px on its longest side; a click is one point (label 1), a dragged box its two corners (labels 2 and 3). Of
  the three masks the best-rated one is taken among those that hold the click (or lie at least 80 % inside the box)
  and cover at most 90 % of the picture; the mask comes back to the frame's size and its largest part (the one
  under the click) is kept. The following between key frames (template match, GrabCut again every N frames, the
  guided filter, the blend over time) is unchanged.
- Fallback: no model, a model that fails or finds nothing believable: GrabCut, exactly as before. object.json
  records `seed_methods` ("efficientsam_ti" or "grabcut" per seed), and a model-cut mask has its own folder key
  (a GrabCut mask keeps the key it always had).

Measured (this 8 GB laptop, other jobs running; a model call took 3.5-13 s, up to 39 s while the PC was paging):

| Picture | Prompt | GrabCut IoU | EfficientSAM-Ti IoU | Reference |
| --- | --- | --- | --- | --- |
| tests' synthetic red square, frames 0, 10, 20 | click / box | 0.998 (0.968-0.976 after the guided filter) | 0.998 (0.966-0.976 after it) | the drawn square |
| `test_media/photos/portrait.jpg` at 960 x 640 | box around the man | 0.711 (ran into the bright window) | **0.848** (0.843 without the guided filter) | MediaPipe's landscape person mask |
| the same photo | click on the jacket | 8.5 % of the picture: part of the jacket's left half | 11.3 %: the jacket's whole left half, clean edges | (no reference; both inside the person) |

So on the easy synthetic square both are perfect; on a real photo the model is clearly better (it misses only the
tie and shirt, which a person mask counts, while GrabCut took part of the window). tests/test_object_mask.py
PromptModelTests (a fake graph: the right mask is taken, the box's corners, a big frame shrunk to 1024 and the
mask full size again, GrabCut when the model finds nothing or fails, the model only when installed with its
checksum) and RealPromptModelTests (the real file: the square by click and box at least 0.95; the portrait box at
least 0.8 and better than GrabCut; skipped when absent); ObjectMaskTests checks that the model runs once for one
seed and the masks still follow the square.

To switch another one on: someone who may download fetches the ONNX file once, runs
`python -c "from checksums import file_sha256; print(file_sha256('efficientsam_s.onnx'))"`, puts the URL, size
and the 64 hex characters into `object_mask.PROMPT_MODELS`, and records them in the table above.
