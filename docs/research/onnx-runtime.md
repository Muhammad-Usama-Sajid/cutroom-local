# ONNX Runtime beside OpenCV's DNN: the measurement

Written 13 November 2026 for plan version 2, item B9 (owner's decision R19: "Add ONNX Runtime now as an optional
shared runtime, subject to benchmarking"). The chooser is `onnx_runtime.py`; its table `USE` is set from the
numbers below.

## What was compared

Cutroom runs two ONNX models with OpenCV 5.0.0's DNN:

| Model | Used by | File (its SHA-256 is pinned) |
| --- | --- | --- |
| open_nsfw (Yahoo, BSD-2-Clause) | the content check, 224 x 224 pictures | `open_nsfw.onnx`, 23.9 MB |
| YuNet 2023mar (MIT) | Reframe's face detection, 640-pixel-wide frames | `face_detection_yunet_2023mar.onnx`, 232 KB |

The content check is `content_policy.OpenNsfw` (checksum `content_policy.MODEL_SHA256`); the face detection is
`tracking.detect_faces` (checksum `tracking.FACE_MODEL_SHA256`).

ONNX Runtime: `onnxruntime` 1.31.1, the CPU build from PyPI (MIT licence; released 26 October 2026; installed into
`.venv` with its two small dependencies, `protobuf` and `flatbuffers`). It adds 48 MB to the install
(`requirements-optional.txt`). Python 3.13.17, Windows 11, the owner's laptop: Intel Core i7-8665U (4 cores, 8
threads), 7.8 GB of memory, Intel UHD Graphics 620. Nothing else heavy ran at the time (free memory was checked
first: about 12.9 GB of the commit limit free; no test suite and no benchmark running).

How: `python -m onnx_runtime --measure <open_nsfw.onnx> <yunet.onnx> [pictures or videos with faces]`. Each
runtime runs in a process of its own; the same synthetic inputs go to both (noise, a gradient, stripes and three
flat colours: six pictures, no photograph), each 30 times after 3 warm-up passes (180 timed runs per row); the
outputs are saved and compared. Threads: each runtime's default and 2
(`cv2.setNumThreads(2)`, `intra_op_num_threads = 2`), because the checks often run beside playback or an export.

- open_nsfw: the network itself, on the blobs `OpenNsfw.score` prepares (resize, crop, mean). Same results: the
  explicit-picture probability within 0.0001 (the policy acts at 0.60 and 0.85).
- YuNet: the way the app runs it, a face detector on 640 x 360 frames (`tracking.WORKING_WIDTH`): OpenCV's
  `cv2.FaceDetectorYN` against `onnx_runtime.OrtFaceDetector` (ONNX Runtime for the network, then OpenCV's own
  steps: padding to a multiple of 32, the score, the boxes and landmarks per stride, `cv2.dnn.NMSBoxes`). Same
  results: every raw output within 0.001, and the faces found - in the six synthetic frames,
  `test_media/photos/portrait.jpg` and five frames each of three golden talks (Janet Lane, Behnken, the Beutel
  interviews) - the same number, every box, landmark and score within 0.05.
- Faster: ONNX Runtime's median time per run at least 10 % below OpenCV's, with both thread settings.

Two things ONNX Runtime needed:

1. `open_nsfw.onnx` was written by onnx 1.23 with IR version 14 and opset 28; ONNX Runtime 1.31 accepts IR 13 and
   opset 26 at most ("Unsupported model IR version: 14"). Its operators (Conv, BatchNormalization, Relu, Pad,
   MaxPool, Add, AveragePool, Reshape, Gemm, Softmax) mean the same in opset 21, so ONNX Runtime gets a copy
   re-stamped in memory (IR 10, opset 21: `onnx_runtime.restamp`, refused for any other operator). The file on disk
   and its checked SHA-256 do not change. The results above show the copy computes the same.
2. YuNet's file declares a fixed 1 x 3 x 640 x 640 input. OpenCV ignores that; ONNX Runtime refuses any other size.
   Its Reshape nodes use -1, so the graph works at any multiple of 32: ONNX Runtime gets a copy whose input height
   and width (and the outputs' anchor counts) are named instead of fixed (`onnx_runtime.any_size`), and runs the
   640 x 384 blob FaceDetectorYN runs.

## The numbers

Run 2 (the final method above). Time per picture or frame in milliseconds, median and 90th percentile:

| Model | Threads | OpenCV | ONNX Runtime | Faster? |
| --- | --- | --- | --- | --- |
| open_nsfw | default | 40.5 / 55.9 | 41.0 / 46.1 | no |
| open_nsfw | 2 | 65.2 / 90.9 | 72.6 / 101.2 | no (slower) |
| YuNet detector, 640 x 360 | default | 26.4 / 33.3 | **15.9** / 21.0 | **yes, 40 % less** |
| YuNet detector, 640 x 360 | 2 | 27.4 / 32.1 | **17.3** / 22.0 | **yes, 37 % less** |

Loading, memory added and the largest difference between the two runtimes' results (default threads):

| Model | Load (ms): OpenCV / ONNX Runtime | Memory added: OpenCV / ONNX Runtime | Largest difference |
| --- | --- | --- | --- |
| open_nsfw | 163 / 560 | 44 / 100 MB | 0.0000007 |
| YuNet | 40 / 264 | 64 / 75 MB | outputs 0.00002; faces 0.00006 (16 faces each) |

Run 1 (an earlier method: both networks alone, YuNet at its declared 640 x 640, no faces compared):

| Model | Threads | OpenCV median | ONNX Runtime median | Largest difference |
| --- | --- | --- | --- | --- |
| open_nsfw | default | 54.0 | 56.3 | 0.0000007 |
| open_nsfw | 2 | 97.3 | 69.3 | 0.0000007 |
| YuNet network, 640 x 640 | default | 37.7 | 22.2 | 0.00002 |
| YuNet network, 640 x 640 | 2 | 58.2 | 26.0 | 0.00002 |

"Memory added" is the working set the runtime added in a process that already had OpenCV and NumPy loaded; an
ONNX Runtime row includes loading its own library.

## The decision

- **YuNet: ONNX Runtime** (`USE["yunet"] = "onnxruntime"`). Faster in both runs and with both thread settings
  (about 40 % less time per frame), with the same faces. A minute of video at 10 frames a second is 600 frames:
  about 16 s on OpenCV, about 10 s on ONNX Runtime. Loading takes about 0.2 s longer, once per Reframe analysis.
- **open_nsfw: OpenCV, as before** (`USE["open_nsfw"] = "opencv"`). No faster with the default threads in either
  run (1 to 4 % slower); with two threads ONNX Runtime was faster in one run and slower in the other. It also loads
  0.3 to 0.7 s slower and uses about 55 MB more memory, so it gives nothing here.
- **Without onnxruntime** (not installed, a DLL that does not load, or a model it cannot run) everything runs on
  OpenCV exactly as before (`onnx_runtime.available`, the fallback in `face_detector` / `load_net`, said once in
  the log). `CUTROOM_ONNX_RUNTIME=opencv` forces OpenCV on a PC where ONNX Runtime misbehaves.

## Not done

- No GPU build of ONNX Runtime (DirectML or CUDA): the laptop has no graphics card of its own, and the CPU build is
  the one R19 asked to measure.
- The installer: PyInstaller finds `import onnxruntime` and will bundle it (about 48 MB more) when it is installed
  in the build environment. Whether the installer should carry it is the coordinator's choice; without it the app
  is as before.
- The measurement should be repeated after an OpenCV or ONNX Runtime upgrade; the command above does it.
