# Export speed report (owner's request 77)

6 November 2026, measured on the owner's PC with nothing else running: Intel Core i7-8665U (4 cores, 8 threads,
15 W laptop processor), 7.8 GB of memory, Intel UHD 620 graphics. Tool: `benchmarks/export_profile.py` (re-run it
the same way; raw numbers in `benchmarks/export-profile.json`).

## In short

- **The cause:** Basic Color with saturation changed is computed by FFmpeg's `geq` filter, which evaluates a written
  formula for every pixel of every frame. At 1080p that costs about **0.63 s per frame**, even with 8 threads. A
  scaled or rotated Transform also runs on `geq` (about 0.75 s per frame). Decoding, encoding and everything else
  together take about 0.07 s per frame.
- **The 670 s:** the 20-second golden talk has 600 frames, every one with Basic Color and 150 with a scaled and
  rotated Transform: 600 x 0.63 + 150 x 0.75 + 600 x 0.07 is about 530 s. Measured on a quiet PC today it took
  **501 s**. The 670 s of the first baseline was the same export on a busier PC.
- **The fix:** the live-playback stand-ins (native FFmpeg filters, already tested against the exact path) export the
  same 20 seconds in **47.6 s, 10.5 times faster**. With the owner's rule (fast by default within the tests'
  tolerance, exact as "Reference quality"), a 10-minute talk with colour and captions exports in about 24 minutes
  instead of 4 hours.

## Where the time goes

One second of the talk (30 frames at 1080p), each variant exported twice with the real export path; the faster run
is shown. The clip in this second has Basic Color (exposure +0.1, saturation 1.1), a Transform (scale 1.1, rotation
2 degrees) and the caption over it.

| Variant | Seconds | Frames per second | What it shows |
| --- | --- | --- | --- |
| Exact export (today's path) | 40.8 | 0.74 | |
| Without Basic Color | 18.2 | 1.65 | Basic Color costs 22.6 s, 0.75 s per frame |
| Without the Transform | 21.2 | 1.41 | the Transform costs 19.6 s, 0.65 s per frame |
| Without the caption | 35.4 | 0.85 | the caption costs 5.4 s in this second (see below) |
| No effects at all | 2.1 | 14.3 | everything except the effects: 0.07 s per frame |
| Live stand-ins (fast path) | 4.85 | 6.2 | 8.4 times faster than exact |
| Exact at normal priority | 35.6 | 0.84 | exports run below normal priority; one sample, within run-to-run variation |

A second with Basic Color only (no Transform): exact 21.4 s, without Basic Color 2.4 s, fast path 4.2 s. Basic Color
alone is **0.63 s per frame on the exact path and about 0.06 s on the stand-in, about 10 times less**.

| Stage | Cost | Notes |
| --- | --- | --- |
| Process start and decoding | 0.17 s per second of 1080p video, about 6 ms per frame | negligible |
| Basic Color (`geq`, saturation mixes the channels) | about 0.63 s per frame | the cause |
| Transform scaled or rotated (`geq` inverse map, nearest pixel) | about 0.65-0.75 s per frame | second cause, only on clips that use it |
| Caption raster | about 0.02 s per frame in a full export | the still is converted again for every cloned frame (scale with colour matrix, format, pad). In a 1-second window it cost 5.4 s because the still is processed from frame 0 up to the window |
| Lossless intermediates | not used by this export | used by range previews and long exports in parts |
| Window and part splitting | none: the whole 20 s export is one FFmpeg process | parts start only for long projects |
| Encoding (x264 "veryfast", CRF 18, 2 threads) | about 18 ms per frame (57 fps alone) | negligible on the exact path; about a quarter of the fast path |

**Threads** (the exact second above): 1 filter thread 94.0 s, 2 threads 66.9 s, 4 threads 43.2 s, 8 threads 35.0 s.
Eight threads do not compete harmfully on this PC (they are the fastest), but they only give 2.7 times one thread:
the 4 real cores do most of the work, and the 4 extra hyper-threads add 23 %. The decoders (2 threads per input) and
the encoder (2 threads) are nearly idle next to `geq`. Priority: exports run below normal so the interface stays
smooth; on a quiet PC it makes no clear difference.

**Fast against exact** on the same second (lossless renders, 30 frames): mean difference 0.23 of 255; 4.3 % of values
differ by more than 1, all at the Transform's edges and fine detail (the stand-in resamples bilinearly, the exact path
takes the nearest pixel), up to 89 on single edge pixels. Basic Color alone stays within 2 of 255 (the existing test:
`test_color_within_one_level`; nothing differs by more than 24).

## The cause of the 670 seconds

The export is one FFmpeg process. About 75 % of its time is Basic Color on `geq` (all 600 frames), about 20 % the
Transform on `geq` (150 frames), and about 5 % the rest (decode, caption, composite, encode). It is neither the
decoder, the encoder, the part splitting nor the priority. `geq` is slow by design: FFmpeg parses and evaluates the
formula for each of 2 million pixels per frame and channel; 8 slice threads help only 2.7 times on this 4-core PC.

The exact path exists because exports were required to match the paused frames bit for bit; the live stand-ins were
written for playback (5 November) and were never used for exports.

## Fixes, with the expected gains

| # | Fix | Gain (measured or estimated) | Exactness |
| --- | --- | --- | --- |
| 1 | **Fast export by default:** the export graph uses the live stand-ins wherever they exist; Export Media gets a "Reference quality (exact pixels, slower)" choice, off by default, which keeps today's path | measured 501 s -> 47.6 s for the golden talk (10.5x); about 0.08 s per frame at 1080p | within the tolerances the tests already use for each stand-in: colour at most 2 of 255; crop and moves identical; scale / rotate resampled bilinearly (mean at most 4 of 255, edges differ); fades at most 3 of 255 |
| 2 | **Stills and captions converted once:** scale, colour conversion and padding run on the single picture before it is cloned, not on every frame | estimated 10-20 ms per frame (12-25 % of the fast path); large on short windows (range previews) | identical pixels (same filters, same single frame) |
| 3 | **Keep 8 filter threads** for exports (fastest measured); no change | - | - |
| 4 | **Later: hardware encoding** (Intel Quick Sync, already supported for verified encoders) when encoding becomes a large share of the fast path | up to about 15 ms per frame | different encoder: by the owner's choice only |
| 5 | **Later: compose in YUV** when no layer needs alpha or blending | estimated 10-20 ms per frame | needs its own parity tests |

The engine keeps exact rendering as its default, so every existing test (many assert bit-exact exports) still runs
unchanged; the fast path is chosen by the export dialog, the render queue and the speed budgets.

## Export budget for this PC

| Export | Budget | Measured |
| --- | --- | --- |
| 1080p, Basic Color + caption on every frame, fast path (default) | 12 fps or faster: a 10-minute talk (18 000 frames) in about 25 minutes | 12.6 fps |
| 1080p, Reference quality (exact) | 1 fps or faster: a 10-minute talk in about 4-5 hours | 1.2 fps |
| 1080p, no effects | 14 fps: a 10-minute talk in about 21 minutes | 14.3 fps |

The performance baseline gets the fast export of the golden talk as its export budget (`export_talk_s`, now the fast
path) plus the exact export of the short golden project (`export_reference_short_s`), so a slower export of either kind
is blocked by the gate from now on.

## Implemented (after this report, following the Performance rule)

| Fix | Result |
| --- | --- |
| 1. Fast export by default | `render_project(..., fast=True)` builds the graph with the stand-ins; Export Media passes it unless the new **Reference quality (exact pixels, about 10 times slower)** box is ticked (off by default; disabled for sound-only files). The engine's own default stays exact, so every exactness test is unchanged. Golden talk: **501 s -> 47.6 s** |
| 2. Stills fitted once | the scale / colour conversion / pad run on the single picture, then it is cloned. Frames verified **identical** (frame checksums) against the old code in three windows of the golden talk. Windows render 6-22 % faster (12.0 -> 9.4 s, 19.9 -> 17.7 s, 14.0 -> 12.9 s); a full fast export changed within run-to-run variation (medians 53.0 -> 50.6 s over alternating runs) |
| Windowed fast renders | the time switch is no longer added to stand-in filters, so range previews and long exports in parts can use the fast path |
| Export budgets | `benchmarks/budgets.py` measures the three golden exports on the fast path (`export_talk_s`, `export_short_s`, `export_motion_s`) and the short one on Reference quality (`export_reference_short_s`); the gate confirms any slowdown with alternating runs of the old and new code |

Tests: `tests/test_fast_export.py` (colour within 2 of 255 in the file's own samples; scaled and rotated pictures within
the stand-in tolerance; a windowed fast render; stills fitted before cloning; the dialog's default and the window
passing the choice on).

**Export budgets recorded** (`benchmarks/budgets/baseline-exports-2026-11-06.json`, quiet PC, after the fixes):

| Golden export | Path | Seconds |
| --- | --- | --- |
| Talk, 20 s at 1080p (Basic Color, Transform, caption) | fast (default) | 48.5 |
| Short, 15 s vertical (zoom, word-pop captions) | fast | 22.1 |
| Motion, 8 s at 1080p (noise, particles, caption) | fast | 136.2 |
| Short | Reference quality | 204.8 (9.3 times the fast path) |

**Next target found by these budgets:** animated graphics. The 8-second motion project (noise drift and particles)
takes 0.57 s per frame on the fast path, now the slowest kind of export; its graphics have no stand-in. To be profiled
the same way before anything is changed (raster generation per frame against the filter graph).

A first full fast export right after the change took 73.6 s and 62.4 s: alternating runs of the old and new code then
gave 51.4 / 54.5 s (old) and 45.3 / 55.9 s (new). This laptop processor slows down after long full-load runs (15 W),
so single runs vary by about 25 %; budgets use medians and alternating re-checks for that reason.

## What changed before the measurements

One line, needed to measure the fast path at all: an export window adds a time switch (`enable`) to the effects so
the expensive formulas skip frames outside the window; several stand-in filters (`format`, `scale`) refuse that
switch, so it is no longer added when the stand-ins are active. The exact path is unchanged.

## Paused frames (order of work step 8, 2026-11-06)

Measured with `benchmarks/paused_profile.py` on the "standard" budget project (20 s of 1080p H.264 with a keyframe
every 2 s; Basic Color with saturation on every clip, a scaled and rotated clip, one caption) at the 540p preview
size, median of 3 on a quiet PC. Before, every paused frame started FFmpeg (148 ms before it does anything on this
PC), which opened the source, sought to the keyframe before the frame and decoded every frame up to it.

| Paused frame | Before | After | After, effects bypassed |
| --- | --- | --- | --- |
| First frame (2.5 s) | 560 ms | 295 ms | 100 ms |
| A new place (12.5 s) | 928 ms | 488 ms | 93 ms |
| The next frame | 875 ms | 473 ms | 103 ms |
| Half a second back | 794 ms | 590 ms | 101 ms |

What changed (frame_server.py, frame_graph.py; Preferences > "Decode and draw paused frames inside Cutroom", on):

1. A persistent decoder per source (PyAV 19.0.2, the same FFmpeg 9.0.2 libraries): decoding continues from the
   previous request, recent frames are kept (48 MB per source, 3 sources), a jump seeks once.
2. The paused frame's filter graph runs in Cutroom's process (libavfilter through PyAV): no FFmpeg start. The graph
   text is parsed by FFmpeg's own token rules; inputs get the buffer parameters FFmpeg's command line gives them.
   Graphs or inputs it does not cover go to FFmpeg's command line (with the decoded frames as raw-video files).
3. FFmpeg runs used to wait up to 100 ms after FFmpeg closed its output; they now wait for the exit itself.

Exactness: every served frame is pixel-identical to the old path (tests/test_frame_server.py: H.264 with B-frames
and colour tags while scrubbing, 25 fps with long keyframe gaps, HEVC, variable frame rate, the command-line
fallback; a sweep over every command's test project: 497 frames identical, 389 of them drawn in-process).

Budgets (benchmarks/budgets.py, the app itself): paused new frame 864 -> 648 ms (-25 %), scrub settle 760 -> 296 ms
(-61 %), frames shown while scrubbing 4 -> 6; paused cold and cached unchanged. For a plain clip with a caption,
stepping to the next frame takes 99-162 ms at 540p (was 341-414) and 237-259 ms at 1080p (was 403-493).

What remains: the exact per-pixel colour effect (about 400 ms of a 500 ms frame here) and jumps far from a keyframe
(decoding from the keyframe cannot be skipped). Question 16 asks whether paused frames should follow Export's
default fast effects (then equal to a default export and about twice as fast with colour effects).
