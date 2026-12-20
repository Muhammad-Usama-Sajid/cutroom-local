# The fast motion-overlay engine (overlay_renderer.py)

The owner's requests 102 and 103 (15 November 2026): a 1-2 minute video with HEAVY motion graphics - glowing icons,
animations and titles on top of the REAL footage - must render fast on his PC (i7-9750H, 6 cores, RTX 2060).
Cutroom's own path drew such a frame in about 0.4 s; HyperFrames about 2 frames a second. Research R1 measured
ThorVG at 41 frames a second for a typical 1080 x 1920 overlay. This module is that engine.

Since 15 November 2026 it is **connected to the timeline and to Export** (section 6): the command
graphic.insert_motion_overlay places ready presets, Export pipes the overlays into its own FFmpeg run.

## 1. What draws the pictures

- **ThorVG** (MIT; C++, by the ThorVG project / Samsung): a vector, Lottie and SVG engine that draws on the
  processor (its software canvas). Version 1.0.4.
- **thorvg-python 1.1.3** (LGPL-2.1): a ctypes binding; its wheel carries `thorvg-1.dll`. Required since Export
  uses it (requirements.txt; question 174 decided by its default, question 192). DEPENDENCIES.md has both rows
  with SHA-256.
- Every ThorVG call goes through one small class, `overlay_renderer._Tvg`. If the binding stops being updated,
  only that class is rewritten over the DLL's C functions (`tvg_engine_init`, `tvg_swcanvas_set_target`,
  `tvg_shape_append_path`, `tvg_lottie_animation_*` ...) with ctypes. Not built now; the binding works.
- **Qt** shapes text (HarfBuzz inside): Urdu Nastaliq, Arabic and every other script, right to left where needed.
  Text is shaped ONCE into outlines; ThorVG fills the outlines on every frame. Fonts: Cutroom's bundled families
  (fonts.py) or a font file.

## 2. The overlay plan (plain data)

```json
{"width": 1080, "height": 1920, "fps": 30, "duration_ms": 90000,
 "layers": [
   {"id": "star", "kind": "shape", "shape": "path", "path": [["M", 0, -90], ["L", 26, -36], ["Z"]],
    "fill": {"type": "radial", "cx": 0, "cy": 0, "r": 90, "stops": [[0, "#FFF7C2"], [1, "#FFB300"]]},
    "stroke": {"color": "#FFFFFF", "width": 6}, "glow": {"color": "#FFC400", "radius": 20},
    "start_ms": 2000, "duration_ms": 5000,
    "transform": {"x": 540, "y": 900, "draw": [{"t": 0, "v": 0, "ease": "Move"}, {"t": 800, "v": 1}],
                  "scale": [{"t": 0, "v": 0, "ease": "Enter"}, {"t": 450, "v": 1}]}},
   {"id": "title", "kind": "text", "text": "صبر کا پھل میٹھا ہے", "font": "Noto Nastaliq Urdu",
    "font_size": 84, "max_width": 960, "start_ms": 2500, "duration_ms": 4000, "transform": {"x": 540, "y": 1560}},
   {"id": "icon", "kind": "lottie", "file": "C:/.../like.json", "size": [380, 380], "slots": {"accent": "#FFD23C"},
    "start_ms": 0, "duration_ms": 3000, "transform": {"x": 300, "y": 600}},
   {"id": "flare", "kind": "sprite", "file": "C:/.../flare.png", "blend": "screen", "size": [700, 700],
    "start_ms": 4000, "duration_ms": 6000, "transform": {"x": [{"t": 0, "v": -200}, {"t": 6000, "v": 1280}], "y": 800}}
 ]}
```

- Layers later in the list are drawn on top. A layer shows from `start_ms` for `duration_ms`.
- `transform`: x / y (where the layer's anchor goes; the anchor is the layer's middle unless `anchor` says
  otherwise), scale, rotation (degrees), opacity (0-1) and draw (0-1: a shape or text drawn on along its outline).
  Each is a number or keyframes `{"t": ms from the layer's start, "v": value, "ease": ...}`. Ease is linear, hold,
  ease_in_out, cubic (with `curve`) or any preset of easing.py - Enter, Exit, Move, Back-out, Back Out, Ease In ...
  The same sampling rules as Cutroom's effect keyframes (effects.effect_value).
- `glow`: a coloured shadow at zero distance (`radius` = the blur, `strength` 0-1).
- `blend` "screen" (sprites only): a light-on-black picture becomes light with its own alpha (alpha = the brightest
  channel), so a plain alpha overlay adds light where it is bright and leaves the footage untouched where it is
  black. Exact for white and grey light, close for coloured light; done once when the plan is compiled.
- Lottie `slots`: the file's own slots (Lottie 1.0 "sid") changed: a colour, a number, or `{"text": "..."}` (the
  file's text document keeps its font and size). A slot the file does not have is an error, never ignored.
- `validate_plan` checks everything and names the first problem in plain words; `compile_plan` also shapes the
  text and reads the sprites. The compiled plan is what the drawing processes receive.

## 3. How a render runs

```
this process                         N drawing processes (default: the physical cores, 6 here)
  compile the plan (text, sprites)     each: its own ThorVG engine with 1 thread, every layer made once,
  start FFmpeg                         frame ranges of `chunk` frames (4), round robin
  take frames in order  <-- shared memory ring per process (bounded: memory_mb, 320 MB default)
  write them to FFmpeg's stdin   -->  FFmpeg: [video] fit to the size -> overlay -> h264_nvenc (or libx264)
```

- Per frame a drawing process only changes what moved (transform, opacity, draw-on, the Lottie frame) and hides
  layers that are not on screen. A frame with nothing on screen is not drawn at all.
- The processes send FFmpeg **RGBA** (straight alpha) by default. Measured with `-benchmark`: reading RGBA from the
  pipe costs FFmpeg about 10 ms of kernel time per 1080 x 1920 frame, and converting it about 18 ms of processor
  time. `pixel_format="yuva420p"` makes the drawing processes convert instead (BT.709 limited range like HD video,
  only inside the drawn area, with OpenCV; 37 % fewer bytes; FFmpeg converts nothing). On the loaded PC it was not
  faster end to end (section 4), so RGBA stays the default until a measurement on a quiet PC says otherwise.
- Encoder: `encoder="auto"` takes the hardware H.264 encoder this PC's own operation test confirmed (hardware.py;
  h264_nvenc on the RTX 2060 with driver 621.24), otherwise libx264 veryfast CRF 20. `video_args` takes any
  export preset's arguments instead.
- Cancel (`cancel.is_set()`), progress (`progress(done, total)`), a time limit (`time_limit_s`, 30 minutes by
  default): checked while waiting. A cancel or an error stops every process and FFmpeg and leaves no file (the
  output is written as `name.part.mp4` and renamed only when complete). A failing drawing process is reported with
  its last error line. The drawing processes are in proc_guard's job, so they end with Cutroom.
- `render_frame(plan, ms)`: one RGBA frame drawn in this process for a paused preview; the last plan's drawer is
  kept, so scrubbing does not load the files again.
- `stream_frames(plan, sink)`: every frame in order to any sink (the integration below uses it).

## 4. Measured on this PC (15 November 2026)

i7-9750H 6 cores / 12 threads, 32 GB, RTX 2060 (driver 621.24), FFmpeg 9.0.2. The PC was fully loaded by other
work during every run (Windows reported 100 % processor load before the runs; one stray `cmd.exe` alone used a
core all day), so these are pessimistic numbers.

benchmarks/overlay_benchmark.py: a 90-second 1080 x 1920 clip of real footage (fam.mp4 looped), 40 layers spread
over the time (8 Lottie icons from the rlottie samples, 16 shapes - glowing stars drawn on, glowing rings -, 8
Urdu and English titles with glows, 8 light sprites with the screen blend; 2.6 on screen on average, 4 at most),
2 700 frames.

| Run (15 Nov) | What | Time |
| --- | --- | --- |
| 07:07, RGBA | making the 90 s source clip once (not part of the overlay's cost) | 45.7 s |
| | compiling the plan (8 titles shaped by Qt, 8 sprites read) | 1.1 s |
| | drawing all 2 700 overlay frames, 6 processes, null sink | **28.3 s (95 frames a second)** |
| | **overlay + FFmpeg overlay + h264_nvenc, end to end** | **90.2 s (29.9 frames a second; real time)** |
| 07:48, 10 s / 5 layers | end to end: yuva420p 16.6 s, RGBA 11.3 s (drawing alone: 11.8 s against 6.7 s) | |
| 07:50, 30 s / 14 layers, A / B twice | end to end: RGBA 64.9 s, yuva420p 63.8 s; RGBA 79.1 s, yuva420p 136.3 s | |

The PC got much busier after 07:30 (the same work took two to four times longer), so only the first run is a fair
picture of the engine; the A / B runs only say that yuva420p did not win. Where the time goes (FFmpeg's own
`-benchmark`, 300 frames, null output): RGBA from the pipe to yuva420p 4.2 s wall (7.5 s user + 3.0 s kernel
processor time), the same from FFmpeg's own colour source 1.2 s; the overlay filter on a plain base 4.5 s from the
pipe, 2.4 s from the colour source. So FFmpeg's reading of 8.3 MB frames through the pipe and its conversion set the
pace, not ThorVG: the drawing processes finish in a third of the end-to-end time. Next steps when this matters:
send only the rows that hold drawn pixels (a smaller moving window with overlay x / y), or a named pipe per overlay
clip so empty stretches send nothing. Previous Cutroom path: about 0.4 s a frame (18 minutes for these frames).

The four frames looked at: a glowing star drawn on inside a glowing ring with a light flare over the table (10.5 s),
an Urdu title right to left with a light flare (33 s), a star and ring at the table edge with a flare on the wall
(56.4 s), a Lottie "like" icon over the door (80.2 s). The footage stays the footage; nothing replaces it.

## 5. Tests

tests/test_overlay_renderer.py (22 tests, about 20-30 s; no network, every Lottie and picture is made by the test):
plan validation in plain words (10 wrong plans), keyframes with easing.py's presets, a 10-frame render in two
real processes (a 20 x 10 red box at a known place and colour on every frame, exactly 200 pixels), the paused
frame equal to the stream's frame, frame order across 3 processes with the smallest ring, a Lottie colour slot
with size and place, a glow around a shape, draw-on (half a line), the screen blend's alpha, layers outside their
time, the yuva420p planes (BT.709 values; within 1 level of FFmpeg's own conversion, checked by hand), yuva420p from
the processes, Urdu words right to left (Qt's cursor positions and ink in each word's range) and English left to
right, cancel (every process gone), the time limit, a failing process reported, the overlay on a real video in
both pixel formats (the box red in the encoded file, the grey video untouched) and a cancelled video render leaving
no file.

Not tested: NVENC itself (tests use libx264; hardware.py tests the encoder), the rlottie samples (their licences
are not stated per file: the benchmark reads them in place from the research lab and never copies or ships them),
Lottie text slots in a real render (the slot JSON is tested).

## 6. Integration (built 15 November 2026: motion_overlay.py; first the plan, then what was built)

Built as planned, with these choices:

- **The graphic and the command.** `effects.Graphic.overlay` holds the plan (kind "motion_overlay"; checked by
  `validate_plan(check_files=False)`, so a moved asset never stops a project loading - the render names it).
  `graphic.insert_motion_overlay` places a READY preset: icon_glow (an icon of the motion asset library with a
  halo whose glow breathes), light_sweep (two gradient bands, or a light picture with the screen blend), asset (a
  Lottie / icon / picture of the library) and text_pop (the look's headline font; Nastaliq gets a stroke).
  Colours, fonts and timing come from motion_look (palette ring / text / cream, card_rise, exit, block_wipe).
  It refuses a protected part (broll.protected_spans). Clips go on a "Motion overlay" track on top; one that
  overlaps the next goes on "Motion overlay 2".
- **New plan fields**: layer kind `svg` (the library's line icons, "currentColor" made the layer's colour; ThorVG
  draws them as vectors), `window` (the layer shows only inside the clip) and `skip_ms` (a clip trimmed at its
  start); `stream_frames(indices=...)` draws only the listed frames.
- **Export** (`media_engine._render_project`, `_motion_overlays`): every overlay clip without effects, speed or
  blend mode becomes part of ONE plan on the timeline's clock (`merged_plan`); those clips are disabled in the graph
  (the timeline keeps its length) and are not rastered. `_build_graph(motion_overlay=hook)` adds the pipe input and
  puts the stream at the place of the highest overlay track among the layers, so a track above still covers it.
  Only the frames inside the clips are sent: one more empty frame ends each run, and `setpts` (N plus each run's
  jump) puts every frame at its sequence frame, so the gaps cost nothing. `_run_render(feed=...)` writes the frames
  into FFmpeg's standard input on a thread; a failed feed fails the export in plain words, a cancel stops FFmpeg
  and the drawing processes. Parts side by side each pipe their own window, drawn by their share of the cores.
- **Raster path** (paused frames, range renders, live playback, and overlays with effects / speed / blend, or in a
  sequence with groups, track mattes or motion blur): `graphics_renderer.draw_motion_overlay` draws
  `render_frame` as the graphic's picture (an animated graphic: a cached sequence for playback), at the clip's
  track like any graphic. `render_frame` keeps the drawers of the last 4 plans.
- **Lottie `recolor`** {"#000000": colour}: a black line icon (useAnimations, catalog slot "currentColor") is
  drawn in the look's colour; the file itself is not changed, so its credit is still found by its path.
- **Measured 15 Nov 2026** (fam.mp4, 21 s 2160 x 4096, 14 overlay clips - 5 icon glows, 3 light sweeps, 3 Lottie
  assets, 3 text pops (one Urdu) - export 1080 x 2048, h264_nvenc, parts side by side; the PC was shared with
  other helpers and at 100 % load for most runs, so the numbers swing a lot). Without / with overlays: 59.0 /
  91.1 s, then 46.7 / 59.9 s (+32 s and +13 s, the first runs); later at full load 55.7 / 182.0, 70.4 / 191.6,
  70.9 / 140.4 and 113.7 / 174.5 s. Drawing the 595 overlay frames alone: 14 s (6 processes). In those slow runs
  the drawing processes waited for FFmpeg (one feed: 595 frames in 124 s of a 128 s run): FFmpeg runs below normal
  priority and its filter thread was starved. One run with yuva420p in the pipe took 305 s (rgba: 128 s), so RGBA
  stays (`motion_overlay.PIPE_PIXEL_FORMAT`). To do: measure again on a quiet PC.
- **Not done**: several overlay tracks are drawn together at the highest one's place (a layer between two overlay
  tracks is under both); a clip's speed or effects take the slower raster path; overlay files are not yet copied
  by "collect project files".

The plan as it was written before the build:

1. **A graphic kind "motion_overlay"** (effects.Graphic, validated by `overlay_renderer.validate_plan`): the plan in
   the sequence's pixels, its times from the clip's start. One clip on a video track; trims shift `start_ms`.
   Command: `graphic.insert_motion_overlay` (Editor method + command_catalog + command_fixtures), so AI plans,
   the CLI and MCP can place it. Its files (Lottie, sprites) are collected like other graphic files.
2. **Export (render_project)**: for each sequence, gather every motion_overlay clip into ONE plan (layers shifted
   by the clip's start, the track order kept). Add one input
   `-thread_queue_size 64 -f rawvideo -pix_fmt rgba -s WxH -framerate FPS -i pipe:0` and, where the clip's track
   sits in the graph, `[below][N:v]overlay=format=auto:eof_action=pass[next]` (overlay_command builds the same
   graph). Popen FFmpeg with `stdin=PIPE` and run `overlay_renderer.stream_frames(plan, sink, cancel=...,
   progress=...)` on a thread whose sink writes to stdin (as `render_over_video` does). Only frames inside the
   overlay clips need drawing: stream from the first clip's start (`-itsoffset`) to the last clip's end.
   A second overlay on another track would need a second pipe: on Windows a named pipe (`\\.\pipe\cutroom-...`,
   made with CreateNamedPipeW through ctypes), which FFmpeg opens as a file. Not needed for one overlay track.
   **Built 16 Nov (helper EXPORTFAST):** each motion overlay track is its own stream - the first on standard
   input, the others on Windows named pipes - composited at its own place in the track order (motion_overlay
   ExportOverlays, media_engine._build_graph's list of overlay inputs); the drawing processes are shared, unused
   pipes are released and a cancel stops every stream. The layers are drawn at the export size when width and
   height scale by the same factor (`drawn_at`, decision 66). Other systems keep one stream at the top track.
3. **Paused frame**: the frame server asks `overlay_renderer.render_frame(plan, t_ms - clip_start)` (RGBA, straight
   alpha) and composites it like any graphic raster at the clip's track (a QImage of Format_RGBA8888 over the
   picture). About 20-60 ms a frame at 1080 x 1920.
4. **Live playback**: render the overlay once into a cached file (stream_frames into FFmpeg as qtrle or VP9 with
   alpha), like the raster cache of graphics_renderer, and play that.
5. **The frozen app**: main.py calls `multiprocessing.freeze_support()` first thing under
   `if __name__ == "__main__":` (spawned processes of a PyInstaller build need it), and build_installer.py collects
   `thorvg_python` with its DLL (`--collect-all thorvg_python`); thorvg-python then moves to requirements.txt.
