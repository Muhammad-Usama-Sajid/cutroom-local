# Time stretch: what FFmpeg 9 on this PC offers, and the licences

Written 13 November 2026 for plan version 2, Phase C "Time stretch (three engines)" (section 6.4 "speed up
quiet parts instead of cutting"). The module is `time_stretch.py`; `media_engine._build_graph` takes every
sped clip's chain from it, so the paused frame, the live preview and the export share one chain. The dialog
is `time_stretch_dialog.py` (Editing Tools > Speed Up Quiet Parts...).

## The FFmpeg on this PC

`ffmpeg -version`: **9.0.2-full_build-www.gyan.dev**, built with gcc 16.2.0 (MSYS2), configured with
`--enable-gpl --enable-version3` and, among many others, `--enable-librubberband`, `--enable-libsoxr`,
`--enable-whisper`. `ffmpeg -filters` lists every filter the engines need:

| Filter | Kind | Used by | Checked |
| --- | --- | --- | --- |
| `atempo` | A->A, adjust audio tempo (0.01-100 per stage) | sound engine "atempo" | yes |
| `rubberband` | A->A, time-stretching and pitch-shifting (Rubber Band Library) | sound engine "rubberband" | yes |
| `asetrate` + `aresample` | A->A, change the sample rate without altering the data; resample | sound engine "pitch" | yes |
| `setpts` + `fps` | V->V | picture engine "frames" (and every speed) | yes |
| `framerate` | V->V, upsamples or downsamples progressive source between frame rates (blends neighbours) | picture engine "blend" | yes |
| `minterpolate` | V->V, frame rate conversion using motion interpolation | picture engine "motion" | yes |
| `tblend` | V->V, blend successive frames | not used (see below) | present |

The Cutroom installer's bundled FFmpeg is the same gyan full build, so the owner's installs have the same
filters; a user's own FFmpeg without `rubberband` gets atempo in its place (`time_stretch.has_rubberband()`
probes once per process, and the dialogs only list Rubber Band when it is there).

## Measured on this PC (13 November 2026)

A 4 s 440 Hz sine at 48 kHz through each sound chain, counted in samples (`-f s16le`):

| Chain | Output | Expected | Difference |
| --- | --- | --- | --- |
| `atempo=2.0` | 95 986 samples | 96 000 (2.000 s) | 14 samples (0.3 ms) short |
| `atempo=0.5` | 382 893 | 384 000 (8.000 s) | 1 107 samples (23 ms) short |
| `atempo=0.5,atempo=0.5` | 764 839 | 768 000 (16.000 s) | 3 161 samples (66 ms) short |
| `atempo=2.0,atempo=2.0` | 48 100 | 48 000 (1.000 s) | 100 samples (2 ms) over |
| `atempo=2.0,atempo=1.5` | 64 157 | 64 000 | 157 samples (3 ms) over |
| `rubberband=tempo=2.0` | 96 000 | 96 000 | exact |
| `rubberband=tempo=0.5` | 384 000 | 384 000 | exact |
| `rubberband=tempo=0.25` | 767 324 | 768 000 | 676 samples (14 ms) short |
| `asetrate=96000,aresample=48000` | 96 000 | 96 000 | exact |
| `atempo=0.5,atempo=0.5,apad=whole_dur=16.0` | 768 000 | 768 000 | exact |

Every atempo stage drops a tail of about 23 ms (its last buffer), so `time_stretch.sound_filters` ends the chain
with `apad=whole_dur=<clip length>,atrim=duration=<clip length>` when it knows the clip's timeline length, as
media_engine does: the sound of a sped clip is then exactly as long as the clip, whatever the engine.

A 10 fps moving square (3 s) at half speed through `setpts=PTS/0.5,framerate=fps=10`: 60 frames, 6.000 s,
the frames in between a blend of the two neighbours. The same checks are tests (tests/test_time_stretch.py).

## The engines, as chosen

Sound (`time_stretch.SOUND_ENGINES`):

- **atempo** (default; always there). Pitch kept. Chained outside 0.5-2.0: `atempo=2.0,atempo=2.0` for 4x,
  `atempo=0.5,atempo=0.5` for 0.25x, `atempo=2.0,atempo=1.5` for 3x, because one atempo above 2 skips
  samples instead of blending them (the FFmpeg documentation says so). The old engine used one stage.
- **rubberband**. Pitch kept; a phase-vocoder stretch that keeps speech clearer at 2-4x than atempo's
  WSOLA-like overlap-add, and the only engine that follows a changing tempo without losing audio (speed_curve
  already uses it for smooth ramps). Offered when the filter exists.
- **pitch** (`asetrate` then `aresample` back to 48 kHz). The pitch follows the speed: the old tape sound, for
  effect.

Picture (`time_stretch.PICTURE_ENGINES`; the clip field `speed_interpolation` keeps its old names
sampling / blend / flow):

- **frames**: `setpts=PTS/speed` and the sequence's `fps` step drops or repeats frames. Exact, cheap, the only
  engine for fast motion.
- **blend**: `framerate=fps=N` after setpts. The two neighbouring source frames weighted by their distance in
  time, with scene-change detection (no blend across a cut). It replaces `minterpolate=mi_mode=blend`, which
  gave the plain mean and ran through minterpolate's slower framework; framerate is cheap enough to play live.
- **motion**: `minterpolate=fps=N:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1`. Invented in-between
  frames from bidirectional motion estimation with overlapped blocks: slow, the best look for slow motion.
  Live playback keeps "frames" for it (it cannot run at playback speed); the paused frame and the export use it.
- `tblend` was looked at and left out: it blends frame n with n-1 without changing the frame count, so after
  `fps` has repeated frames it gives an uneven mix (A, A, (A+B)/2, B); `framerate` does the right thing.

## Licences

- **Rubber Band Library** (Breakfast Quay): GPL-2.0-or-later, with a commercial licence sold separately. The
  gyan.dev FFmpeg build is itself GPL (`--enable-gpl --enable-version3`, so GPLv3 for the whole binary).
  Cutroom is to be free software under GPL-3.0-or-later (decisions R03, Q4), so a GPL Rubber Band is fine:
  nothing is sold and the source will be public. The plan's note "removes the GPL need for ramps" (Signalsmith
  Stretch, MIT) matters only if Cutroom ever ships under another licence; it is not needed now.
- **atempo, asetrate, aresample, setpts, fps, framerate, minterpolate, tblend**: part of FFmpeg's own LGPL
  core (libavfilter), usable in the LGPL or the GPL build alike.
- **Signalsmith Stretch** (MIT) and **RIFE** (MIT, AI frame interpolation): not in FFmpeg and not on this PC;
  an own binding would be new work. Not done.

## Not done, and questions

- Up to 8x for the quiet parts (the brief) needs the clip speed limit raised from 400 % in project.py (read-only
  in this task); the command and the dialog stop at 4x until then.
- The sound engine per clip needs a Clip field (`speed_sound`) in project.py; until it exists the engine is one
  app-wide choice (the dialog's "Sound of the fast parts", kept in `CUTROOM_SPEED_SOUND` for the session), and
  `time_stretch.sound_engine_of(clip)` already reads the field when a project carries it.
- The rate conform is a command (`clip.conform_rate`, Editor.conform_clip_rate) without a menu entry or a
  checkbox in the Clip Speed dialog yet (main_window was limited to one new action in this task).
