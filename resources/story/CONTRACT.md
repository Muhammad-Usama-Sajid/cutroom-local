# The story page contract (what Cutroom's story renderer expects)

A **story** is one HTML page that draws an animation on a canvas. Every frame follows from the time `t` alone, so
Cutroom can draw any frame, in any order, in more than one browser page at once, and a still matches the render.
Cutroom renders the Style Library's reference pages exactly as they are built; a page Claude writes in a style
follows the same rules. Written for Cutroom (decision 84); the renderer is `story_render.py` with
`resources/story/render_story.mjs` and `page_shim.js`.

## What the page must set

| Name | What |
|---|---|
| `window.seek(t)` | Draws the frame at `t` seconds. May return a promise; Cutroom waits for it. |
| `window.DURATION` | The story's length in seconds (a number above 0). |
| a canvas | `<canvas id="stage" width=".." height="..">` (else `window.STAGE`, else the largest canvas). The size in the markup is the page size, e.g. 720x1280. |

## What the page may set

| Name | What |
|---|---|
| `window.__ready = true` | Set it when the page is ready (fonts loaded, setup done). If the page's code mentions `__ready`, Cutroom waits for it. |
| `window.SPANS` | `[[a, b], ...]` in seconds: only these ranges are drawn, one clip each. Outside them the plain video plays. No spans = one clip of the whole length. Spans must lie inside the length and must not overlap. |
| `window.TRANSPARENT` | `true`: the frames keep their transparency (ProRes 4444 clips laid over the video). |
| `window.scoreSound` + `window.SFX.render(score, seconds, 48000, {voiceover})` | The library's sound score: Cutroom renders it offline to a 48 kHz WAV, with `voiceover: true` (the quieter mix under his own voice) unless asked otherwise. |
| `window.renderScore(sampleRate)` | Instead of the above: a promise of the channels (`Float32Array`s, or an `AudioBuffer`). |
| `window.loadFootage(url)` or `window.loadARoll(url)` | For styles drawn over his video. Cutroom calls it once; the page's video element (made with `document.createElement('video')`) then always shows the edited video's exact frame at the time being drawn. |

## How Cutroom draws it

- **Offline.** The page is served from `http://cutroom.story/`. Google Fonts and Three.js r128 (cdnjs) are served
  from Cutroom's local cache (`<data>/story_assets`, made once by `style_library.fetch_assets`). Every other
  internet request is refused and reported by `check_page`.
- **Sharp.** The output size comes from the caller (default: the short side at 1080, so 720x1280 -> 1080x1920).
  Every canvas keeps the size the page asks for (`canvas.width` still reads 720), while its pixel store is that
  many times bigger; drawing calls, shadows, blur filters, pixel reads and WebGL viewports are mapped onto it. No
  picture is enlarged afterwards.
- **Footage.** Before each `seek(t)` the edited video's frame at `t` (scaled to cover the output size, its shape
  kept) is put into the page's video element; `videoWidth` / `videoHeight` are its pixel size; `currentTime`,
  `duration`, `readyState`, the `loadeddata` / `seeked` events behave like a paused video.
- **Frames out.** JPEG frames for opaque pages, PNG for transparent ones, piped to FFmpeg: H.264 (yuv420p, CRF 16)
  or ProRes 4444 with alpha. One clip per span (`story-01.mp4`, ...). The score: `score.wav`.
- **Limits.** One Node process per job, with its browser and FFmpeg, ended as a whole on cancel or the time cap.
  1-2 browser pages at once (a third only when asked), and a second only while free memory allows.

## What check_page reports

The page does not load or has errors; `seek` or `DURATION` is missing; the spans are wrong; it asks the internet for
something; a font is not in the local cache; the average frame takes more than 250 ms; the frames are empty or one
flat colour.
