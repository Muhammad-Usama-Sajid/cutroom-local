# Timing contract — current renderer, V2 M2 foundation

- **Project/edit clock:** integer milliseconds, half-open clip intervals
  `[start_ms, end_ms)`. Source In/Out, protection, approval provenance and keyframe
  positions retain their original millisecond domains. No source frame number
  substitutes for a source timestamp. Existing project timing is not rescaled.
- **Rate:** schema 3 retains integer `fps` unchanged, or stores an exact ratio
  string such as `30000/1001` / `24000/1001`. Schema 1/2 load with integer-rate
  behavior preserved. `Project.frame_rate` exposes a validated Fraction. Older
  executables cannot read schema 3. Sequence Settings and Export expose ratios;
  Match Sequence retains the exact ratio, not a decimal approximation.
- **Source time:** FFmpeg input-side accurate seeking at `clip.in_ms` (relative
  to the source's container start), with original inter-stream PTS offsets kept.
  The graph trims relative input time, converts video with FFmpeg's `fps` filter
  to the explicit project CFR, and resamples sound to 48 kHz. Audio/picture are
  not independently reset to STARTPTS for timed media. Still graphics/images
  explicitly clone a single frame. Source VFR PTS are consumed by FFmpeg;
  original files are not replaced by assumed equal-frame-count CFR media.
- **Effect time:** clip-local video time after CFR conversion plus signed
  `effect_offset_ms`, allowing split/trim animation continuity. Keyframes are
  evaluated continuously at that clock; supported interpolation is retained.
- **Paused evaluation:** `sequence_frame_time` selects the nearest project
  frame for DISPLAY. `sequence_frame_stamp` retains its exact Fraction for
  evaluation and boundary decisions. An actual 16 2/3 ms sample cannot activate
  a clip starting at 17 ms just because the label rounds to 17. Active source
  clips retain the full graph's original CFR phase and effect clock; the selected
  original-PTS frame is isolated after CFR and before currently spatial effects,
  retaining its timestamp until effects finish. Cache identity describes that
  same canonical graph/sample, independent of transport-seek optimization.
- **Composition clock/format:** all layers and the base use `1/lcm(rate numerator,
  1000)` seconds, representing both the rational project rate and millisecond
  edits exactly. Integer tick offsets and boundary gates prevent frame-sized
  rounding of off-grid clip starts. All picture inputs normalize to the same
  8-bit straight RGB format, avoiding inactive clips/effects changing chroma/color
  negotiation for an active plain clip. Final delivery remains Rec.709 SDR.
- **Fast transport:** once per source-file version, worker-side metadata supplies
  its stream timebase (normal import already supplies it). A seek shift is an
  integer number of source ticks AND milliseconds; those exact ticks are restored
  BEFORE CFR/effects. This preserves original phase even on VFR. Seeking near EOF,
  on unknown/higher-depth formats or without verified metadata decodes from
  original In. Hints are bounded to 512
  versions, invalidated by file identity/ctime/mtime/size, and never change cache
  pixel identity. No source-frame count or nominal source FPS proves equivalence.
- **Playback/export:** shared graph and original sources. Exact rational rate is
  passed to FFmpeg; UI frame stepping computes absolute frame indices rather
  than accumulating 33/42 ms increments. UI time is still integer milliseconds,
  not a new editing-timebase migration. 54 unencoded full-graph/paused samples
  on CFR/VFR at 30, 30000/1001 and 24000/1001 now agree BIT-FOR-BIT with animated
  picture and non-grid adjacent clip starts. This repairs actual neighbor and
  color-negotiation differences; exhaustive media/protected decoded coverage and
  real long-form acceptance remain open. Do not enable Auto Edit from numeric ranges.
- **Execution workers:** paused rendering and export share a cap of four filter
  workers, limited to available logical CPUs (minimum one). This changes slice
  concurrency, not sampling, expressions, filter order or clocks. Bit-exact raw
  RGBA/effect-order and actual PNG/MP4/audio/PTS comparisons against one worker
  are in `tests/test_filter_workers.py`; the 54 full-graph references remain.

Exotic rational rates whose exact common-clock denominator exceeds FFmpeg's
signed 32-bit rational limit receive an explicit unsupported-clock error. No
silent rate rounding occurs. All integer rates 1–120 and the supplied fractional
presets are representable.

Automated evidence: integer-schema migration/undo/reopen; exact output rate;
six-second 30000/1001, 24000/1001 and dropped-frame VFR fixtures with timed white
flashes/audio pulses at start/middle/end and an adjacent cut at three seconds.
Decoded picture/sound onset error stays within one project frame plus 1 ms
container/measurement resolution. This is not long-form dialogue, every retained
source-frame coverage or real phone VFR acceptance. Original protection metadata
survives save/reopen; its human/semantic gate remains open.

Cancellation: probes drain both pipes in a timed communicate loop, polling every
100 ms and terminate/reap (then kill/reap if needed) within two-second stages.
Import, relink and standalone draft construction pass their cancellation token.
Existing render and analyzer lifecycle/output safety remain in force. Tests use
both a real in-flight ffprobe and a child filling both pipe buffers; existing
render/analysis tests cover their running cancellation. No proxy jobs exist yet.

The final ten-minute synthetic checks (`benchmarks/m2-clock-final.json`) compare
actual decoded input picture PTS/audio onset to output, rather than assuming
ideal marker times in an already offset/dropped-frame source. Added error is
at most 33.833 ms (29.97 CFR), .458 ms (23.976 CFR), and 33.667 ms (29.97 VFR):
one frame +1 ms bounds are unchanged. Raw input/output offsets are retained.
Only start/middle/end markers are measured; real dialogue, exhaustive protected
coverage, native Windows viewing/listening and segment continuity remain pending.

The capped-worker implementation reran all three ten-minute fixtures in
`benchmarks/regression-current-preview-sync.json`. The maxima remain exactly
33.833/.458/33.667 ms respectively, within the unchanged bounds. Source A/V
offsets remain visible in the evidence, separate from added mapping error.
