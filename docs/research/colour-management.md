# Colour management (plan v2 C20)

Written 14 November 2026. Code: `colour_management.py`; tests: `tests/test_colour_management.py`.

## The choice

- **Input colour space per media item.** Found in the file's tags (ffprobe: `color_transfer`, `color_primaries`,
  `color_space`): PQ and HLG are HDR, BT.2020 is wide-colour SDR, sRGB and everything else is Rec.709. Camera logs
  (Sony S-Log3, Panasonic V-Log, ARRI LogC3 / LogC4, Apple Log, DJI D-Log, Canon Log 3) have no tag FFmpeg reads, so
  the owner chooses them in the Media Bin (the Colour button). Saved as `Source.color_input` (schema 20; "" = found in
  the file). Command: `source.color_input` (models may use it).
- **Working space, Monitor and every export: Rec.709 SDR** (BT.1886 display, 100 nits), as before.
- **HDR "natural" look (the default for PQ / HLG) keeps the chain used since 5 November**
  (`media_engine.hdr_tone_map_filters`: zscale to linear, tonemap mobius 0.7, peak 1000 nits, hues kept), with or
  without OpenColorIO. An existing HDR project renders byte for byte as before.
- **OpenColorIO** (optional) bakes ONE 33-point `.cube` LUT per transform, and FFmpeg's `lut3d` (tetrahedral) applies
  it in the shared graph right after decoding. So the paused frame, live playback, cached ranges and the export get
  the same pixels. Used for: camera logs (ACES 2.0 SDR 100-nit Rec.709 output transform), Rec.2020 SDR to Rec.709 (a
  gamut conversion, BT.1886 gamma 2.4 both ways) and the optional "ACES 2.0 film look" for PQ / HLG (the inverse ACES
  2.0 HDR 1000-nit output transform, then the SDR one). Config: the built-in
  `studio-config-v4.0.0_aces-v2.0_ocio-v2.5`, pinned so a newer OpenColorIO keeps the same look.
- **Rec.709 / sRGB media and graphics:** no filter is added; the graph text is unchanged byte for byte.
- **Without OpenColorIO:** HDR uses the natural chain (also for a chosen film look); logs and Rec.2020 are shown as
  they are, and the Media Bin says so in the warning colour.

## Measurements (14 November 2026, 60 frames, 1080p, 4:4:4, mean absolute error against the SDR original)

| HDR to SDR | PQ | HLG |
| --- | --- | --- |
| Today's zscale + tonemap chain | 10.5 | 8.5 |
| The same curve as an OpenColorIO 33-point LUT | 17.0 | 40.2 |

The LUT version was worse (its HLG decode was wrong, probably the 1000-nit display normalisation) and not faster, so
the natural look stays on the zscale chain and the OpenColorIO "natural" recipe was removed.

Baking one LUT on the owner's laptop: 0.07-0.08 s for a camera log, 0.17-0.21 s for Rec.2020 and the ACES HDR looks
(35 937 points through the OpenColorIO CPU processor). Each `.cube` is about 1 MB.

Test pattern (S-Log3 / S-Gamut3.Cine code values through the real render path): the paused frame is within 4 levels
of what OpenColorIO computes directly for every patch, and the exported H.264 frame is within 4 levels of the paused
frame. Example: S-Log3 grey 105 -> 98, bright 153 -> 186, dark 64 -> 35 (the flat log picture gets its contrast back).

## The LUT cache

`<data>/cache/luts` (next to the raster cache), else a folder in the system's temporary folder (tests, scripts). A
file is named `<space>-33-<hash>.cube`, the hash over the recipe text (the transform, the config, `RECIPE`), the grid
size and the OpenColorIO version: a new version or a changed recipe bakes again; the same one is reused (in memory,
then from disk). It is written to a temporary file and renamed, so a half-written LUT is never read. A failed bake
does not stop the render: the fallback above is used.

## Where the transform applies

- `media_engine._build_graph` calls `source_colour_filters(source)` (= `colour_management.input_filters`) for every
  non-graphic layer: paused frames, live playback (the same graph), cached ranges and the export.
- `frame_server.prepare`: a source with any colour transform keeps FFmpeg's own decoding (as HDR did).
- Proxies: an HDR file's proxy is tone-mapped with the natural chain (as before). It is used only while the media
  shows the natural look; for another choice the preview reads the original, so a later choice never shows a stale
  proxy. Other proxies keep the file's colours and the graph converts them like the original.

## Licence

OpenColorIO 2.6.0 (`opencolorio` wheel): BSD-3-Clause, "Copyright Contributors to the OpenColorIO Project". The
built-in ACES config comes from the OpenColorIO-Config-ACES project, BSD-3-Clause under the same copyright line (its
LICENSE, checked 14 November 2026); it is compiled into the library. OpenColorIO only writes Cutroom's own LUTs; it
never reads a user's file. Row in DEPENDENCIES.md; `requirements-optional.txt` pins it; the installer bundles only
`OpenColorIO_2_6.dll` from the wheel's `bin` folder.
