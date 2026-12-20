# 05 - Video and audio engine technology: what Cutroom should adopt (13 November 2026)

Researcher topic: the engine of a high-end editor in 2025-2026 (hardware decode / encode, GPU compositing, playback,
colour, professional formats, plug-ins, interchange, MLT / GStreamer), the audio side (loudness, real-time audio,
plug-in hosting, AI voice cleaning, Islamic audio), and packaging / performance on Windows.

**How this was researched.**

**1. Measurements on the owner's laptop (13 November 2026).** These were run with the bundled
`dist\Cutroom Local\ffmpeg\ffmpeg.exe` 9.0.2 (Gyan full build) on the owner's laptop: Core i7-8665U, Intel UHD 620,
8 GB.
- Only about 0.7 GB of memory was free.
- Another FFmpeg process was running at the same time.
- So the absolute times are pessimistic. The ratios between methods matter more than the absolute times.
- The test clip was `test_media/golden/talking_head/nasa_60_seconds_janet_lane_1080p.mp4` (1080p30 H.264 High).
- All outputs went to the scratchpad. Nothing in the repository was changed.

**2. Web pages fetched on 13 November 2026.** The shared web-search budget for this turn ran out before my first
search, so I could not run open searches. Every web fact below comes from a page I fetched directly. Where I could not
check a fact, the text says "not verified".

**3. Cutroom's own documents:**
- RENDER_ENGINES.md
- PERFORMANCE_IMPLEMENTATION_PLAN.md
- SPEED_REPORT.md
- TIMING_CONTRACT.md
- plan v2 (`reports/source/plan_v2_content.py`)
- CAPABILITY_REGISTER.csv
- the code: `hardware.py`, `media_engine.py`, `native_color.py`, `live_playback.py`, `proxies.py`, `audio_meter.py`

**The most important finding.** Cutroom's bundled FFmpeg 9.0.2 already contains almost every engine technology on
the list:
- libplacebo and Vulkan;
- D3D11VA and D3D12VA;
- QSV (oneVPL), NVENC / NVDEC and AMF;
- SVT-AV1 4.2, libaom and rav1e;
- VVenC 1.15;
- the Vulkan ProRes and FFV1 encoders;
- the whisper filter with a VAD model option;
- arnndn, LADSPA, rubberband, lcms2 and libvmaf.

So adopting these is mostly a matter of choosing and verifying, not of adding new dependencies. The second finding is
just as important: **on this laptop's Intel UHD 620, the GPU *filter* paths are slower than the CPU, while the
fixed-function *codec* blocks (Quick Sync) are clearly faster.** The plan should follow the measurements, not the hype.

---

## 1. Top 10 recommendations (value to this owner divided by effort)

| Rank | Item | Gap in Cutroom today | Licence | Hardware | Effort | Value |
|---|---|---|---|---|---|---|
| 1 | **Hardware export beyond H.264.** Extend `hardware.py`'s operation-tested probe to `hevc_qsv` / `hevc_nvenc` / `hevc_amf`, and to `av1_*` where the GPU has it. Offer "Fast export (graphics chip)" for H.264 and HEVC. | Hardware export is H.264-only and opt-in (register t23.h-265-export: "GPU export stays H.264-only"). HEVC export uses libx265, which is very slow on 4 cores. | FFmpeg (already shipped) | Intel UHD 620 and later (QSV), NVIDIA GTX 10-series and later, AMD | S (1 day) | High. Measured: h264_qsv is **1.9x faster** than x264 veryfast at nearly the same VMAF. hevc_qsv is **7.7x faster** than x265 "fast". |
| 2 | **Quick Sync decode for proxies, analysis and import jobs**, chosen only after an operation test on this PC (like the encoders), never assumed | Planned (plan v2 6.x "Hardware decoding scaled on the GPU", 16-24 h; register §8.hardware-decode-verification "Pending"). My test shows the GPU-scaling half fails on this driver, and D3D11VA without zero-copy is *slower* than the CPU. | FFmpeg | QSV / NVDEC / AMF | M (2-3 days) | Medium-high. QSV decode measured **1.47x faster** than 4-thread software decode, and it frees the CPU for the filters. Proxies about 2x faster with QSV encode plus decode. |
| 3 | **HDR / Log / iPhone footage through a baked 3D LUT** (OpenColorIO 2.5 bakes it once, FFmpeg `lut3d` applies it) | Planned rows "HDR tone mapping as a baked 3D LUT" (8-12 h) and "Colour management" (22-30 h). Today HDR uses zscale + tonemap mobius on every frame. | OCIO BSD-3; FFmpeg | CPU | M (3-5 days with the first input transforms) | Medium-high if the owner films on an iPhone (it records HLG / Dolby Vision by default). Measured: a 33-point LUT costs **about 37 ms per 1080p frame against about 90 ms** for zscale + tonemap (2.4x). |
| 4 | **A recitation-safe sound profile plus Bayan de-reverb.** Recitation: no gate, gentle denoise, no de-reverb, the reverb tail kept. Bayans recorded in mosques: WPE de-reverberation (NumPy, CPU). | Cleanup has a gate, afftdn, EQ, compressor and limiter, but nothing knows that recitation must be treated differently, and nothing removes room echo. | nara_wpe: MIT | CPU, about real time or better (not measured) | M (2-4 days) | High for this owner. Mosque Bayans are the most common recording with echo. Recitation is the content that ordinary voice tools damage most. |
| 5 | **Small ONNX voice-cleaning models next to DeepFilterNet:** GTCRN (48 K parameters, MIT) as the instant option, DPDFNet 48 kHz "hr" (Apache-2.0 code) as the quality option, through the ONNX Runtime Cutroom already ships | DeepFilterNet is planned (Phase C, 10-14 h, optional 26 MB). Neither GTCRN nor DPDFNet is mentioned in the plan. | MIT / Apache-2.0 (check the weights' licence pages) | CPU. GTCRN: real-time factor 0.07 on an i5-12400 (its README). | M (2-3 days on top of the DeepFilterNet module) | Medium-high. "Enhance Speech" in seconds instead of minutes on 4 cores, with a choice of strength. |
| 6 | **An "Upload master" export preset per platform:** YouTube 1080p / 1440p with high quality, AAC 48 kHz stereo at 384 kbps, BT.709 tags, faststart, closed GOP at half the frame rate; Shorts 1080x1920 | Export defaults exist (1080p or 2K, decision X9), but no preset follows YouTube's published upload rules. | - | - | S (under 1 day) | Medium. Better quality after YouTube re-encodes, with no guessing. |
| 7 | **VST3 plug-ins and studio effects through Spotify's pedalboard**, run in a helper process as render-and-replace | No plug-in hosting at all (the register has 0 rows for VST / CLAP / LV2). | GPL-3.0 (compatible with Cutroom's GPL-3.0-or-later) | CPU | M (3-5 days) | Medium. The owner could use free and paid voice plug-ins (de-essers, EQs, reverbs for nasheeds) that he may already own. |
| 8 | **Faster lossless intermediates:** UT Video instead of FFV1 for range previews and long-export parts, chosen by free disk space | FFV1 level 3 with 2 threads (`media_engine.py:3117`, `render_ranges.py:200`) | FFmpeg (native encoders) | CPU, disk | S (1 day plus parity tests) | Medium. Measured on 150 frames at 1080p: UT Video **2.2 s against 5.5 s for FFV1 (2.4x)**, but the files are 1.8x bigger. |
| 9 | **sounddevice (PortAudio) for voice-over recording and an exact audio clock** | The plan lists "no voice-over recording". Playback uses QAudioSink with a 250 ms buffer. | MIT | Any sound card (WASAPI) | M (3-4 days) | Medium. A narrator track for documentaries and Shorts recorded inside Cutroom, synced to the picture. |
| 10 | **More professional delivery formats:** DNxHR HQ / HQX `.mxf` / `.mov` hand-off, and AV1 (SVT-AV1 preset 8) as an optional "small archive" format | DNxHR is not offered (register t23.intermediate-video-formats). There is no AV1 export. | FFmpeg (dnxhd, libsvtav1 BSD-3-Clause-Clear) | CPU | S (1 day) | Low-medium. Useful when working with an editor who uses Resolve or Avid, and for archives. Not for uploads (see section 2.2). |

**Lower in the ranking, but in the report:**
- smart rendering of untouched segments (L);
- a libplacebo GPU path, only for PCs with a dedicated GPU (L);
- Python 3.14 and the free-threaded build (wait);
- Nuitka (no);
- an OFX host, GStreamer / GES and VVC (avoid for now; section 4).

---

## 2. Detailed findings

### 2.1 Hardware encoding on Windows (NVENC / QSV / AMF / D3D12 / Vulkan)

**What it is.** The fixed-function video encoders inside graphics chips. FFmpeg 9.0.2 in Cutroom has:
- `h264/hevc/av1_nvenc`;
- `h264/hevc/av1_qsv`;
- `h264/hevc/av1_amf`;
- `h264/hevc/av1_d3d12va`, new in FFmpeg 8.1 according to ffmpeg.org;
- `h264/hevc/av1_vulkan`;
- `*_mf` (Media Foundation).

**What FFmpeg's release news says** (ffmpeg.org, fetched 13 Nov 2026):
- **FFmpeg 8.0 "Huffman" (22 Aug 2025) added:**
  - Vulkan AV1 encoding;
  - the Vulkan FFV1 encoder and decoder;
  - Vulkan ProRes RAW decoding;
  - Vulkan VP9 decoding;
  - the `whisper`, `colordetect`, `pad_cuda` and `scale_d3d11` filters.
- **FFmpeg 8.1 "Hoare" (16 Mar 2026) added:**
  - Vulkan ProRes encode and decode;
  - DPX decode;
  - D3D12 H.264 / AV1 encoding;
  - the `scale_d3d12`, `mestimate_d3d12`, `deinterlace_d3d12`, `drawvg` and `vpp_amf` filters.
- The news page has no entry for 9.0, and I could not search for one.

**Measured on the owner's laptop** (300 frames, 1080p30, 13 Nov 2026; quality by VMAF against the source; noisy machine):

| Encoder | Settings | Time | Size | VMAF |
|---|---|---|---|---|
| libx264 | veryfast, CRF 18 (Cutroom's preview / export style) | 8.8 s | 11.35 MB | 95.9 |
| **h264_qsv** | medium, global_quality 21 (Cutroom's `hardware.py` arguments) | **4.6 s** | 10.87 MB | 95.2 |
| **hevc_qsv** | medium, global_quality 23 | **6.9 s** | 9.60 MB | 94.2 |
| libx265 | fast, CRF 22 | 52.8 s | 8.30 MB | 94.8 |
| libsvtav1 (v4.2.0) | preset 10, CRF 32 | 18.6 s | 10.27 MB | 94.3 |
| libsvtav1 | preset 8, CRF 32 | 24.2 s | 9.45 MB | 95.5 |
| av1_qsv | - | fails: "This version of runtime doesn't support AV1 encoding" (UHD 620 has no AV1) | | |

**Why it matters for this owner.**
- A 10-minute Bayan is 18 000 frames.
- At these rates, the encode alone takes about 9 min with x264 and about 4.6 min with Quick Sync.
- HEVC through libx265 takes about 53 min, against about 7 min with Quick Sync.

Once the slow `geq` effects move to the fast path (SPEED_REPORT fix 1: the encoder is "about a quarter of the fast
path"), the encoder becomes the next bottleneck. SPEED_REPORT row 4 already predicted this.

**Cutroom today.** `hardware.py` operation-tests `h264_nvenc` / `h264_qsv` / `h264_amf`. That is the right
pattern, and it is ahead of most hobby editors, which trust `-encoders`. The probe is used for preview preparation and
for an opt-in export.

**The gap and the proposal.**
- Add HEVC rows and AV1 rows to `ENCODER_ARGS`, each tested by encoding 6 frames, exactly as now.
  - **AV1 hardware** exists only on NVIDIA RTX 40 and later, Intel Arc and Core Ultra, and AMD RX 7000 and later. It
    will simply not pass on the owner's UHD 620, and that is fine.
- Add a 10-bit HEVC test (`-pix_fmt p010le`) for HDR or log hand-off later.
- Add a "Fast export (graphics chip)" switch in Export Media, with the measured VMAF note: "about 1 VMAF point below
  software at the same size".

**Effort:** S. The tests are a copy of the existing H.264 probe tests.

**Confidence:** high (measured).

**Caveat.** Quick Sync quality at the same bitrate is a little below x264 (95.2 against 95.9 here). For uploads this
does not matter, because YouTube re-encodes everything. For an archive master, software stays the default.

### 2.2 AV1, HEVC and VVC for YouTube and Shorts

**What YouTube itself asks for** (support.google.com/youtube/answer/1722171, fetched 13 Nov 2026):
- MP4 with the moov atom at the front, and no edit lists.
- **H.264 High profile**, progressive, CABAC, 2 B-frames, closed GOP at half the frame rate, VBR.
- AAC-LC, Opus or Eclipsa Audio, 48 kHz.
- SDR bitrates:
  - 1080p30: 8 Mbps;
  - 1080p60: 12 Mbps;
  - 4K30: 35-45 Mbps.
- Stereo audio at 384 kbps.
- BT.709 for primaries, transfer and matrix.
- **AV1 and HEVC are not on the page.**

**What this means.**
- Exporting AV1 or VVC for YouTube gives no visible gain, because YouTube re-encodes everything. It only costs time:
  SVT-AV1 preset 10 is about 2x slower than x264 here.
- VVC (libvvenc 1.15 is in the build) is accepted by no major upload platform I know of (not verified by search this
  turn). **Skip VVC.**
- What helps YouTube quality is to upload a *high-quality* master. A common creators' practice, which I could not
  verify by search this turn, is to upload 1080p material at 1440p so that YouTube gives it its better-quality
  encodes. Cutroom already offers 2K (decision X9), so the "Upload master" preset (rank 6) can set this up as a
  documented choice. It is not a promise.

**AV1's place.** It is an optional "small archive" format. SVT-AV1 preset 8 gave the best size at good VMAF here: 17 %
smaller than x264 at VMAF 95.5.

**Licence:**
- SVT-AV1: BSD-3-Clause-Clear plus the AOM patent licence (not re-checked this turn: its GitLab project page now says
  "This project is archived", so the repository has moved; check the new home before citing it);
- libaom: BSD-2;
- rav1e: BSD-2.

**Effort:** S. **Confidence:** high for the YouTube facts (official page); medium for the 1440p advice.

### 2.3 Hardware decoding and GPU scaling (decode-ahead for playback and proxies)

**Measured** (300 frames of 1080p H.264, output discarded):

| Path | Time | Note |
|---|---|---|
| Software, 4 threads | 2.02 s | |
| `-hwaccel qsv` (frames copied back to memory) | **1.38 s** | 1.47x faster, and the CPU is free |
| `-hwaccel d3d11va` (frames copied back) | 4.07 s | **2x slower**: the copy back from the GPU costs more than it saves |
| `-hwaccel vulkan` | 2.02 s | no gain |
| QSV decode + `vpp_qsv` scale to 540p | **fails** ("Could not create the texture (80070057)") | |
| D3D11 decode + `scale_d3d11` to 540p | **fails** ("Unsupported pixel format") | |
| Software decode + CPU scale to 540p | 2.29 s | |

**Lessons:**
1. On this laptop, Quick Sync decode helps and D3D11VA hurts.
2. The GPU-scaling half of plan row "Hardware decoding scaled on the GPU" (16-24 h) does not work with this driver and
   build as written. The parameters may need tuning, but it must be **operation-tested per PC exactly like the
   encoders**, with software as the fallback.

The register row `§8.hardware-decode-verification` already says "Runtime listings do not establish feature support".
The measurements confirm that this caution is right.

**Where it pays most:**
- the proxy builder (QSV decode plus QSV all-intra encode, `-g 1`);
- the Watch pass and the vision sampling, which decode whole files;
- Whisper's audio extraction does not benefit (audio only).

For live playback, PyAV in `frame_server` could open its decoders with `hwaccel` (PyAV 14 and later support it). The
copy back from the GPU and the colour conversion must be included in the parity tests, because hardware decoders may
round chroma differently. Bit-exactness against the software decoder is not guaranteed, so use it for **preview and
proxies only**, never for the exact export path.

**Effort:** M. **Confidence:** high for this PC; other PCs differ, hence the operation test.

### 2.4 GPU compositing from Python / Qt (libplacebo, Qt RHI, Vulkan / D3D12, wgpu-py, CuPy, OpenGL)

**Measured libplacebo** (Vulkan on the UHD 620, through `hwupload` / `hwdownload`):

| Job (1080p) | CPU path | GPU path |
|---|---|---|
| Colour (saturation / brightness / contrast), 300 frames | `eq` 2.1 s; `colorchannelmixer` (exact matrix saturation) 4.5 s | libplacebo (YUV) 12.5 s; RGBA 8.2 s |
| HDR PQ to SDR tone mapping, 120 frames | zscale + tonemap mobius 14.5 s | libplacebo bt.2390 14.8 s; with Vulkan decode 15.0 s |
| 33-point 3D LUT, 120 frames | `lut3d` tetrahedral 8.2 s (16-bit) | libplacebo `lut=` 16.2 s |
| ProRes 422 HQ encode, 150 frames | `prores_ks` 23.4 s | `prores_ks_vulkan` 65.0 s |
| FFV1 encode | 5.5 s | `ffv1_vulkan` fails |

(For reference: the current exact `geq` saturation path took 99 s for 60 frames, about 1.6 s per frame on the busy
machine. SPEED_REPORT measured 0.63 s per frame on a quiet machine.)

**Conclusion for the owner's laptop:**
- **A GPU compositor would make Cutroom slower, not faster.** The integrated GPU shares the memory, and every frame
  is copied in and out.
- GPU compositing pays only when decode, composite and encode all stay on the GPU, ideally on a dedicated card (for
  example NVDEC, then `scale_cuda` / `overlay_cuda`, then NVENC, or the Vulkan equivalents).
- The real speed-up on this PC is to keep replacing `geq` with native CPU filters. SPEED_REPORT fix 1 and
  `native_color.py` already do this, and `colorchannelmixer` computes matrix saturation about 20-100x faster than
  `geq`.

**libplacebo as an optional "GPU engine" for strong PCs.**
- The filter can take several inputs (`inputs=N`), each with crop and position expressions, fill colour and corner
  rounding.
- It also does LUTs, debanding, tone mapping (bt.2390 with dynamic peak detection, Dolby Vision RPU) and mpv-style
  custom GLSL shaders.
- **MLT, the engine of Shotcut and Kdenlive, added exactly this in v7.42.0 (3 Oct 2026):** "a `placebo` GPU module
  built on libplacebo for scaling, debanding, dithering, tone mapping, and mpv-style hook shaders on D3D11, Vulkan,
  and OpenGL" (github.com/mltframework/mlt/releases, fetched 13 Nov 2026).
- **Verdict:** the right later route, but only for PCs whose operation test shows a gain. It is not a priority for
  the owner. Effort L (parity tolerances, new tests). Licence: libplacebo is LGPL-2.1 and already inside the FFmpeg
  build.

**Qt RHI.**
- PySide6 6.12 exposes `QRhi` (its class list appears in the Qt for Python docs).
- Qt documents QRhi as a semi-public API with limited compatibility promises (from my knowledge of the Qt docs; the
  page I fetched was truncated).
- The use for Cutroom is the **monitor**: draw the decoded 540p or 1080p frame and the overlays (safe guides, mask
  handles, scopes) as a texture, instead of converting frames to `QImage` and painting them on the CPU.
- Gain: a few ms per frame and smoother scaling when the monitor is large. Effort M. Medium-low priority, because the
  bottleneck is the graph, not the paint.

**wgpu-py** (BSD-2, about 700 stars, "in development", API may change with WebGPU; fetched 13 Nov 2026):
- a clean Python route to D3D12 / Vulkan compute;
- but writing Cutroom's own GPU effects would double the effect code and break preview-equals-export parity;
- **avoid for now.**

**CuPy** works on NVIDIA only. **Skip:** the owner's laptop has an Intel GPU.

### 2.5 Real-time playback architecture (decode-ahead, frame caches, proxies, smart rendering)

**What high-end editors do:**
- Resolve, Premiere and Final Cut decode ahead on several threads;
- they keep a frame cache in RAM and a render cache on disk ("smart cache" / background render of heavy parts);
- they use optimized media or proxies;
- they "smart render" untouched segments (copy the compressed source when nothing changed).

**Cutroom's state** (plan v2 and the register):
- persistent PyAV decoders with recent frames kept (48 MB per source, 3 sources);
- a live graph with the sound card as the clock;
- 540p all-intra proxies with verified timing;
- prepared ranges cached by their real inputs;
- long exports in parts joined without re-encoding.

The planned rows cover the rest:
- background preparation of heavy segments 3 s after an edit (12-16 h);
- playback that drops pictures, not sound (13-19 h);
- patches that name the time they touched (6-8 h).

These are the right priorities, and the same ideas MLT, Kdenlive and libopenshot use. Nothing new to add except:

- **Smart rendering of untouched source spans.**
  - When an export has spans with no effect, title or caption over them, the source's compressed GOPs could be copied
    and only the cut points re-encoded (the LosslessCut / "smart cut" technique).
  - For a cuts-only Bayan archive copy, a 60-minute export could take minutes instead of about 21 min (SPEED_REPORT
    no-effects rate).
  - **But** most of the owner's exports have captions over every frame, so the gain is narrow.
  - It also needs matching encoder parameters (profile, level, SPS / PPS), and Cutroom's own rule that exports read
    the original media is kept.
  - Effort L (more than 5 days, with risk). **Recommendation:** later, only for a "Quick cut (no effects)" export mode.
- **Faster lossless intermediates** (rank 8). UT Video encodes 2.4x faster than FFV1 at 1.8x the size. Use it when
  the disk has room; FFV1 otherwise. Both are lossless, so pixels are identical and the parity tests stay valid.

### 2.6 Colour management (OpenColorIO, ACES 2.0, HDR to SDR, LUTs)

**OpenColorIO releases** (github.com/AcademySoftwareFoundation/OpenColorIO/releases, fetched 13 Nov 2026):

| Version | Date | What matters |
|---|---|---|
| 2.4.0 | Oct 2024 | ACES 2 preview, Python 3.13 wheels |
| 2.4.2 | Mar 2025 | ACES 2 official |
| 2.5.0 | Oct 2025 | **built-in ACES 2.0 configs**, Vulkan, hue curves |
| 2.5.1 | Jan 2026 | **Python 3.14 wheels** |
| 2.5.2 | May 2026 | **security fix CVE-2026-42450, LUT-parser buffer overflows** |
| 2.6.0 | Oct 2026 | Apple Log 2, SMPTE ST 2136-1 CLF, no new wheels listed |

Licence: BSD-3-Clause.

**What to adopt.**
- Use OCIO **only to build LUTs**, never in the per-frame path: `ocio.Baker` writes a `.cube` from:
  - an input space (Apple Log / Log 2, iPhone HLG, S-Log3, D-Log, V-Log);
  - to Rec.709 with the ACES 2.0 output transform.
- FFmpeg's `lut3d` then applies it on the CPU. Measured: **37 ms per 1080p frame against about 90 ms** for today's
  zscale + mobius chain.
- The same baked LUT is identical in preview and export, which keeps Cutroom's parity rule.
- **Security:** treat imported `.cube` files as untrusted. Pin OCIO 2.5.2 or later if it ever parses user LUTs. FFmpeg
  parses Cutroom's LUTs today, so keep the 3D-LUT size limits in `lut_effect`'s validation.

**Why it matters for this owner.**
- Phone footage of mosques and travel is often HLG or Dolby Vision HDR.
- Log footage needs an input transform to look right.
- Plan v2 rates this "P2, P1 if you shoot log or HDR". **Ask the owner** (section 5).

**Effort:**
- M for the baked HDR LUT (the planned 8-12 h is realistic);
- the full module stays at 22-30 h.

**Confidence:** high (measured and official).

### 2.7 Professional formats (ProRes / DNxHR, image sequences, alpha)

**Cutroom has:**
- ProRes 4444 with alpha and ProRes 422 HQ (`prores_ks`);
- image sequences (`image_sequence.py`).

**Gaps:**
- **DNxHR** (the `dnxhd` encoder is in the build: profiles dnxhr_lb / sq / hq / hqx / 444) is useful for an editor
  friend on Avid or Resolve Free on Windows, where ProRes decoding is fine but some workflows prefer DNxHR. Effort S.
- **ProRes RAW decode** (FFmpeg 8.0) and **APV decode** (Samsung's new professional codec, FFmpeg 8.0) come with the
  build for free. Let ffprobe-based import accept them; add only an import test.

**The Vulkan ProRes encoder** was measured 2.8x slower than the CPU here. Do not use it on this laptop.

### 2.8 OpenFX hosting, OTIO, MLT, GStreamer / GES

- **OpenFX.**
  - MLT added "basic OpenFX filter plugin support" in v7.38.0 (22 Apr 2026) and multithreading in v7.40.0 (25 Jun 2026).
  - Most OFX plug-ins worth having (Neat Video, BorisFX, Sapphire) are commercial and licensed per host.
  - The free ones (openfx-misc) are GPL and were written for Natron.
  - An OFX host is a C API with threading and memory rules. In Python it would need a helper process.
  - Plan v2 already rates it P3 (150-220 h with roto and GPU transitions). **Keep it there.**
- **OTIO.**
  - Beta 18 (6 Nov 2025) and Beta 18.1 (9 Nov 2025) added an `enabled` flag on effects, per-track and per-clip colour,
    and Python 3.13 wheels.
  - Beta 17 (Jun 2024) moved the adapters (AAF, CMX 3600, FCP XML, FCPX XML, xges) into the `OpenTimelineIO-Plugins`
    package.
  - Cutroom's interchange import (commit 908106b) and its OTIO export exist. The one gap: **write the marker colour and
    clip colour into OTIO's new colour fields** (Beta 18), so Resolve and Premiere round-trips keep the owner's
    colour labels. Effort S.
- **MLT as an engine.** Its 2025-2026 releases are strong:
  - v7.34 (Nov 2025): FFmpeg 8 support;
  - v7.36 (Dec 2025): Qt 6 only, Vulkan hardware decoding;
  - v7.38 (Apr 2026): hardware preview scaling;
  - v7.40 (Jun 2026): an `rnnoise` module;
  - v7.42 (Oct 2026): libplacebo and ducking in the `mix` transition.

  Moving Cutroom onto MLT would mean rewriting the render engine and losing the bit-exact preview-equals-export
  contract, so **no**. The plan's "ADOPT-IDEA" verdict stays right. The new idea to borrow is the per-PC
  hardware-scaling switch, with a software fallback.
- **GStreamer / GES.** It would be a second media stack of hundreds of MB, with no gain over FFmpeg 9 for this owner.
  **Skip**, as plan v2 already says.

### 2.9 FFmpeg 8 / 9 filters useful to an editor (already in Cutroom's build)

| Filter | Use for this owner | Status in Cutroom |
|---|---|---|
| `whisper` (`vad_model`, `vad_threshold`, `vad_min_speech_duration`, `vad_min_silence_duration`, `use_gpu`, `queue`, `max_len`, `format=json`) | VAD inside the filter: fewer invented lines over silence | Used. The VAD options are known in plan v2 5.2 (Silero ggml model); check that they are wired |
| `arnndn` | RNNoise voice denoise | Built (commit 908e24b) |
| `dialoguenhance` | Lifts the centre dialogue from stereo or 5.1 music mixes | New idea: nasheed plus voice clips from phones |
| `speechnorm` | Speech-aware level normalisation that does not pump | Could replace a compressor on Bayans (test) |
| `apsyclip`, `adynamicequalizer`, `deesser`, `asubboost` | Mastering and voice polish | `deesser` built (908e24b) |
| `afwtdn`, `anlmdn` | Wavelet and non-local-means denoisers (CPU, no model) | Alternatives to afftdn for hiss |
| `afir` | Convolution reverb with an impulse response | Recitation reverb "taste" (2.12) |
| `drawvg` (8.1) | Vector drawing inside the graph | Low value; Cutroom draws with Qt |
| `colordetect` (8.0) | Detects the real range and alpha use of a source | Import check for wrong-range phone videos (S) |
| `scdet`, `blackdetect`, `freezedetect` (also Vulkan variants) | Scene / black / frozen detection | Used by Auto Edit and Cut Black |
| `libvmaf`, `xpsnr` | Objective quality checks for export presets | Could check "Fast export" quality automatically (S) |
| `lcms2`, `iccdetect`, `iccgen` | ICC profiles of stills | Photos from phones with Display P3 profiles: convert correctly (S) |

### 2.10 Audio: loudness standards per platform (2026)

- **Spotify** (support.spotify.com, fetched 13 Nov 2026):
  - -14 LUFS (ITU-R BS.1770) "Normal";
  - -11 "Loud", with a limiter at -1 dB;
  - -19 "Quiet";
  - keep true peak below -1 dBTP, or below -2 dBTP if the master is louder than -14 LUFS.
- **YouTube, Instagram, Facebook and TikTok do not publish a normalisation target** on their help pages. The widely
  reported YouTube figure of -14 LUFS comes from creators' measurements (not re-verified by search this turn).
- **Cutroom has:**
  - targets of -14 (Shorts, streaming sites) and -16 (talks, podcasts) in `audio_meter.py`;
  - publishing checks at -14 ± 1 LU;
  - a two-pass linear loudnorm with a before / after report (commit 79e5ebe).

  This is already correct practice.
- **One proposal:** set the true-peak ceiling of the "Upload master" at **-1.5 dBTP** for AAC uploads. This follows
  Spotify's lossy-codec advice; YouTube re-encodes to AAC and Opus. **Effort:** trivial.

### 2.11 AI audio: voice isolation, de-reverb, enhancement, auto-mixing

| Tool | What it does | Licence | Hardware | Verdict |
|---|---|---|---|---|
| **DeepFilterNet** (already planned) | 48 kHz denoise; LADSPA plug-in | MIT or Apache-2.0, code **and** models | CPU | Keep as planned |
| **GTCRN** (github.com/Xiaobin-Rong/gtcrn) | Ultra-light denoiser: 48.2 K parameters, 33 MMACs/s. VCTK-DEMAND PESQ 2.87 against 2.81 for DeepFilterNet (its table). Streaming real-time factor 0.07 on an i5-12400. In sherpa-onnx since Mar 2025. LADSPA plug-in since Jan 2026 | MIT | Any CPU | **Adopt** as the instant "Light cleanup". It is a 16 kHz model, so use it for speech analysis and quick fixes, not for the final 48 kHz master |
| **DPDFNet** (github.com/ceva-ip/DPDFNet, arXiv 2512.16420, Dec 2025) | DeepFilterNet2 with dual-path RNN. 8 / 16 / **48 kHz "hr"** models, 10-14 MB ONNX, 2.4-7.2 GMACs; streaming API; in sherpa-onnx | Apache-2.0 code; **the weights' licence is on Hugging Face, check it** | CPU (benchmark the 48 kHz model on 4 cores) | **Evaluate** as "Enhance (strong)" |
| **sherpa-onnx** (k2-fsa, Apache-2.0, 15.9 k stars) | One ONNX runtime for speech enhancement (GTCRN, DPDFNet), VAD, diarization, source separation (Spleeter, UVR), punctuation | Apache-2.0 | CPU | Use as the loader for these models, *or* call ONNX Runtime directly (Cutroom ships 1.31.1). Speaker detection (12913b0) chose MFCC without a model; sherpa-onnx's diarization stays the upgrade path |
| **WPE de-reverberation** (`nara_wpe`, MIT, NumPy) | Classic blind de-reverb by long-term linear prediction; offline and online variants | MIT | CPU, no model | **Adopt for mosque Bayans** (see 2.12). Not machine learning, so there are no licence or model risks. Single-channel use needs a check and a benchmark (the README talks about multi-channel) |
| **ClearerVoice-Studio** (Alibaba / ModelScope, Apache-2.0, 4.6 k stars) | MossFormer / FRCRN enhancement, separation, 16 to 48 kHz speech super-resolution, target-speaker extraction | Apache-2.0 | GPU-leaning; CPU not documented | Reference. Super-resolution could rescue phone-call or WhatsApp audio in documentaries (L, heavy) |
| **Mel-Band RoFormer dereverb** (anvuew, Hugging Face) | Strong vocal de-reverb (SDR 18.8-20.4), mono and stereo checkpoints | **GPL-3.0** (compatible with Cutroom) | Heavy on CPU (RoFormer); about minutes per minute (not measured) | Optional download for "Strong de-reverb", only when WPE is not enough |
| **python-audio-separator** (UVR models; MIT code) | Voice and music separation; denoise; de-echo models | MIT code; **each model has its own terms** | CPU ONNX for MDX | Remains a deferred row (register deferred.audio-separation, owner's decision). Its main use here, removing music under a speaker, matters for documentary clips that contain music (Islamic rule) |
| **Resemble Enhance** (MIT code, 2.5 k stars) | Denoise plus "enhance" (bandwidth and distortion repair), 44.1 kHz | Code MIT; **weights' licence not stated** | GPU practically | Skip until the weights' licence is clear |
| **VoiceFixer** | Noise, reverb, clipping and low-bandwidth repair in one model | Code MIT; weights not stated; Docker image about 10 GB | CPU possible, slow | Skip |
| **Adobe Podcast "Enhance Speech"** | The quality bar owners compare against | Cloud only | Online | Not offline. Uploading the owner's Bayans is a privacy choice. Never by default |

**Auto-mixing and auto-ducking.** Cutroom already ducks as editable volume keys at -12 dB and mutes under recitation
(R15 / B14). MLT added ducking to its `mix` transition in v7.42, the same idea. Nothing new is needed.

**Room-tone fill.** No dedicated tool was found in my fetches. The method is simple:
1. take 1-2 s of the speaker's own silence from the speech map;
2. loop it with crossfades (`acrossfade`) under cuts, so a removed pause is not dead silence.

This is a natural follow-up to the speech map (commit 38a76ca). Effort S-M. Value: Bayan cuts sound natural.

### 2.12 Islamic audio specifics (recitation clarity, echo and reverb taste)

This section is based on audio engineering principles and Cutroom's own rules. I could not search for sources this
turn, so treat it as reasoned guidance and confirm it with the owner.

**Recitation must not be "cleaned" like speech:**
- **Long held vowels (madd) and nasal sounds (ghunnah)** are quiet, sustained tones. Noise gates and aggressive
  spectral denoisers cut or "underwater" them.
- **Sibilant letters (س ص ز ش)** are part of correct tajweed. A strong de-esser blurs them.
- **Fast compressors** pump during long madd.
- **The reverb tail is often wanted.** Many famous recitations are recorded with room or hall reverb, and listeners
  expect it.
- **Proposal: a "Recitation" sound profile, applied automatically to protected recitation ranges.** These ranges are
  already known (R07 / X1, verse captions 1075956). The profile:
  - turns off the gate and the de-reverb;
  - limits afftdn or the model denoise to a mild strength;
  - uses a gentle de-esser threshold;
  - uses a slow compressor, or `speechnorm`;
  - never time-stretches or edits, which is already a rule.

  It extends the existing rule "the recitation is protected and never cut or sped up" to "never processed harshly".
  Effort S-M.
- **Optional "Add masjid reverb"** for dry recitations: FFmpeg `afir` with an impulse response file. The IR must be
  licensed. The OpenAIR library has CC-BY IRs, but its terms were not verified this turn. Off by default; the owner's
  taste decides.

**Bayans recorded in mosques** have the opposite problem: hard, echoing rooms and far microphones lower
intelligibility, especially for Urdu consonants. WPE de-reverb (2.11) plus the existing cleanup chain is the
model-free route. It is also useful *before* Whisper, because de-reverbed speech transcribes better (a known effect in
far-field ASR; the reason WPE exists).

**Nasheeds under speech** are already handled (R15).

### 2.13 Real-time audio engine and plug-in hosting

- **Current state.** Live playback uses `QAudioSink` with a 250 ms buffer, and the sound card's clock paces the
  frames. This is a good design.
- **sounddevice** (MIT; PortAudio bindings; WASAPI and an ASIO option on Windows) adds:
  - recording, for a voice-over track;
  - precise stream time and latency queries;
  - low-latency audio scrubbing.

  **Use it only for the voice-over recorder at first** (rank 9). Keep QAudioSink for playback unless a measured
  problem appears. **miniaudio's Python binding** is smaller but less maintained (not re-verified). Prefer sounddevice.
- **pedalboard** (Spotify; **GPL-3.0**; 6.5 k stars; tested on Python 3.10-3.15; Windows amd64 wheels; fetched
  13 Nov 2026):
  - hosts **VST3** on Windows (AU on macOS only);
  - has built-in effects (compressor, reverb, gate, EQ and more);
  - has a live `AudioStream`.

  CLAP and LV2 are not mentioned. Use:
  - "Apply plug-in" as render-and-replace on a clip, the same pattern as Stabilize;
  - **in a helper process**, because a crashing third-party plug-in must not take Cutroom down;
  - with the original kept and one undo.

  GPL-3.0 is compatible with Cutroom's GPL-3.0-or-later. Effort M.
- **Carla** (GPL-2.0-or-later; LV2 / VST / CLAP) is a large separate program. Skip.
- **CLAP** has no mature Python host (not verified this turn). Skip.

### 2.14 Packaging and performance on Windows

- **PyInstaller.** Keep it. Cutroom's build is folder-based plus Inno Setup.
  - PySide6 6.12 and PyAV 19 are the heavy parts.
  - The startup baseline was 451 ms to construct and show the window, plus a 715 ms stall in `inspect.findsource`
    (PERFORMANCE_IMPLEMENTATION_PLAN). That stall is a code issue to remove, not a packager issue.
  - Measure with `python -X importtime` and import heavy modules (onnxruntime, cv2, anthropic) lazily, on first use.
  - Expected gain: 0.5-1.5 s off cold start. Effort S.
- **Nuitka.** The download page (nuitka.net, fetched 13 Nov 2026) shows **4.3.5 stable**, Python up to 3.14, and the
  licence **AGPL-3.0 for Nuitka itself**, with created binaries "not bound" by it. The commercial tier (€250 a year)
  adds obfuscation, which Cutroom does not need as a GPL project. Nuitka could cut startup a little, but compiling
  PySide6 plus NumPy, OpenCV and PyAV is slow and fragile. **Not worth it now.**
- **Free-threaded Python 3.13 / 3.14** (docs.python.org how-to, fetched 13 Nov 2026):
  - single-thread overhead "about 1 % on macOS aarch64 to 8 % on x86-64 Linux";
  - more memory per object (`None` is 32 bytes against 16);
  - extensions without free-threading support re-enable the GIL.

  The tracking site (py-free-threading.github.io/tracking, fetched 13 Nov 2026) lists:

  | Package | Free-threading support from |
  |---|---|
  | NumPy | 2.1 |
  | PySide6 | 6.12.0 |
  | PyAV | 15.1 |
  | SciPy | 1.15 |
  | Pillow | 11.0 |
  | opencv-python | no version |
  | onnxruntime | not listed |
  | PyInstaller | not listed |

  Cutroom's heavy work runs in FFmpeg processes and in PyAV / NumPy calls that already release the GIL. **Gain: small.
  Risk: high** (OpenCV, ONNX Runtime and PyInstaller are not ready, and memory use is higher on 8 GB). **Wait**, and
  re-check in mid-2027.
- **Memory on 8 GB.** Every new model in this report is small:
  - GTCRN under 1 MB;
  - DPDFNet 10-14 MB;
  - DeepFilterNet 26 MB;
  - WPE has no model.

  The heavy ones (RoFormer de-reverb, ClearerVoice super-resolution) must go through the existing "one heavy job"
  rule.

---

## 3. Where Cutroom is already ahead or on par

- **Operation-tested hardware encoders** (`hardware.py`). Most editors trust `-encoders` or the driver list. Cutroom
  encodes real frames first. Extend the same idea to decoders and GPU filters (2.3).
- **Bit-exact preview and export from one graph**, with a written timing contract (rational rates, a common clock,
  54 bit-for-bit samples). Few open-source editors have this. Shotcut and Kdenlive accept preview differences.
- **The FFmpeg 9.0.2 build** already has libplacebo, Vulkan, D3D12, QSV / NVENC / AMF, SVT-AV1 4.2, VVenC, whisper
  with VAD, arnndn, LADSPA and libvmaf. MLT only reached libplacebo in Oct 2026.
- **Loudness.** The two-pass linear loudnorm, meters with true peak and LRA, -14 / -16 targets and publish checks
  are on par with Resolve or Premiere for this use.
- **Islamic rules in the audio path:** nasheeds only, ducking at -12 dB, silence under recitation, and protected
  recitation. No other editor has these.
- **HDR to SDR on import, ProRes 4444 alpha, interchange import with a "left out" report, and Whisper inside
  FFmpeg.** These are on par with commercial editors for this owner's needs.

## 4. Things to avoid, and why

1. **A GPU compositor on this laptop** (libplacebo, Vulkan compute, wgpu-py or OpenGL effects for export). Measured
   slower than the CPU on the UHD 620 for colour (2-6x), tone mapping (equal), LUTs (2x) and ProRes encode (2.8x). It
   would also break preview-equals-export unless every effect is written twice. Revisit only for dedicated GPUs, with
   an operation test.
2. **VVC (H.266) export.** No major upload platform asks for it, and encoding is slow.
3. **AV1 as the upload default.** YouTube's page asks for H.264. AV1 costs about 2x the encode time for about 10 %
   smaller files that YouTube re-encodes anyway.
4. **D3D11VA decode without zero-copy.** Measured 2x *slower* than the CPU here.
5. **Free-threaded Python now.** OpenCV, ONNX Runtime and PyInstaller are not ready, there is an 8 % single-thread
   penalty, and memory use is higher.
6. **Nuitka.** It is fragile with PySide6, PyAV and OpenCV, and the gain is small.
7. **An OFX host, GStreamer / GES, or moving to MLT.** Large work, a second stack, and the parity contract is lost.
   Borrow ideas only.
8. **Models with unclear weight licences** (Resemble Enhance, VoiceFixer, individual UVR models) until each licence
   is read and recorded in the dependency register.
9. **Cloud "Enhance Speech" by default.** Uploading Bayans or recitations is a privacy choice. Offline comes first.
10. **De-reverb, gate or strong de-ess on Quran recitation by default** (2.12).

## 5. Open questions for the owner

1. **Do you film on an iPhone or other phone with HDR (HLG / Dolby Vision) on, or in Log?** If yes, the baked-LUT
   colour work (rank 3) moves up to P1. *Default if no answer:* keep it P2 and build only the HDR LUT.
2. **Recitation sound: do you like the mosque or hall reverb on recitations, or do you want them dry?** *Default:*
   keep whatever reverb the recording has, and never add or remove it automatically.
3. **Bayans with room echo: should Cutroom offer "Reduce room echo" (WPE) automatically when it hears strong echo, or
   only as a button?** *Default:* a button plus a suggestion, never automatic.
4. **Fast export through the graphics chip: may it be the default for Shorts and YouTube uploads** (about 1 VMAF point
   lower, about 2x faster encode)? *Default:* off for exports, on for previews (as today), with a clear switch.
5. **Do you own VST3 plug-ins (for example iZotope, Waves, FabFilter, or free ones) that you want to use inside
   Cutroom?** *Default:* build pedalboard hosting after the voice-cleaning models, not before.
6. **Will you record voice-overs (narration for documentaries or Shorts) inside Cutroom?** *Default:* yes, plan the
   sounddevice recorder as P2.
7. **Upload at 1440p for 1080p material** (bigger files, possibly better YouTube quality)? *Default:* offer it as a
   choice in the Upload master preset, with 1080p as the default.

---

### Sources (all fetched 13 November 2026 unless stated)

- FFmpeg news (8.0 "Huffman" 22 Aug 2025; 8.1 "Hoare" 16 Mar 2026): https://ffmpeg.org/index.html#news
- YouTube recommended upload encoding settings: https://support.google.com/youtube/answer/1722171
- Spotify loudness normalisation: https://support.spotify.com/us/artists/article/loudness-normalization/
- OpenColorIO releases (2.4.0 to 2.6.0, CVE-2026-42450): https://github.com/AcademySoftwareFoundation/OpenColorIO/releases
- OpenTimelineIO releases (Beta 17, 18, 18.1): https://github.com/AcademySoftwareFoundation/OpenTimelineIO/releases
- MLT releases (7.28 to 7.42): https://github.com/mltframework/mlt/releases
- SVT-AV1 GitLab (now archived): https://gitlab.com/AOMediaCodec/SVT-AV1/-/releases
- pedalboard: https://github.com/spotify/pedalboard
- DeepFilterNet: https://github.com/Rikorose/DeepFilterNet
- GTCRN: https://github.com/Xiaobin-Rong/gtcrn
- DPDFNet: https://github.com/ceva-ip/DPDFNet
- sherpa-onnx: https://github.com/k2-fsa/sherpa-onnx and https://k2-fsa.github.io/sherpa/onnx/speech-enhancement/index.html
- ClearerVoice-Studio: https://github.com/modelscope/ClearerVoice-Studio
- nara_wpe: https://github.com/fgnt/nara_wpe
- Mel-Band RoFormer dereverb: https://huggingface.co/anvuew/dereverb_mel_band_roformer
- python-audio-separator: https://github.com/nomadkaraoke/python-audio-separator
- Resemble Enhance: https://github.com/resemble-ai/resemble-enhance
- VoiceFixer: https://github.com/haoheliu/voicefixer
- python-sounddevice: https://python-sounddevice.readthedocs.io/en/latest/
- wgpu-py: https://github.com/pygfx/wgpu-py
- PySide6 QRhi: https://doc.qt.io/qtforpython-6/PySide6/QtGui/QRhi.html
- Free-threaded Python how-to: https://docs.python.org/3/howto/free-threading-python.html
- Free-threading package tracking: https://py-free-threading.github.io/tracking/
- Nuitka download page: https://nuitka.net/doc/download.html
- Local measurements: the bundled FFmpeg 9.0.2 on the owner's laptop. These were short benchmarks under memory
  pressure, so the ratios are reliable and the absolute times are pessimistic. The commands and outputs are in this
  session; the test files are in the scratchpad `enc\` folder.
