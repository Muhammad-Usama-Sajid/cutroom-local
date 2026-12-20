# Changelog: Asset Hub (extension)

## 0.2.0 (2026-11-14)

- Generate picks the newest working image or video model from the core's dated model table (model_catalog), never a retired one, and says why when the key lists only retired models; once per session a retired saved model for its own task is replaced, with a status line.
- Tests pass a fixed date where a model's stop date matters.

## 0.1.0 (2026-11-07)

First release, built against Extension API v2 with the v2.1 rows of docs/ASSET_HUB.md (order of work step 12).

- Search: the asset library first, then the online sources whose keys exist or that need none (Pexels, Unsplash,
  Pixabay, Openverse, Wikimedia Commons, Iconify, Freesound, Poly Haven; Flaticon through the browser import).
  Safe search asked from every source that offers it; every thumbnail and every download through Cutroom's
  content check before it is shown or kept.
- Licences: one table of what each licence allows; every result and library record carries the licence, its
  URL, the required credit and the use (commercial / noncommercial); the guard refuses what the terms forbid, ND
  items may be animated but not changed, NC items are allowed with the use recorded.
- Fetch into the library with provenance (source, creator, licence, credit, download date) and into the Media Bin,
  or onto the timeline at the playhead; one undo step. A second fetch of the same item reuses the library copy.
- Generate: a picture through a Gemini key that allows images (generateContent with IMAGE, or Imagen), else a
  local placeholder card (the prompt's words on a Brand Kit colour) so a plan is never stuck; the prompt gate.
- Finish: recolour (the Brand Kit's accent by default; SVG icons through the core's recolour), centred crop,
  colour match to the frame at a time, background removal (the core's person segmentation for stills) and the
  three bundled animation templates (pop-in, ken-burns, icon-spin; template format v2 with an image parameter).
- Credits: the lines the licences require, as text or markdown (Copy Credits; the Publishing extension reads
  them); optional credits for everything with `credits_always`.
- The command-layer commands asset.search, asset.fetch, asset.generate, asset.finish and asset.credits with
  examples on the fixture `asset-hub` (a basic editor, the two CC0 samples, the playhead at 2 s), for Auto Edit
  and the Self-Test.
- Keys per source (DPAPI through the app) under Keys...; the free-tier notice before transcript text goes to a
  Gemini key.
- The Self-Test's install check: search, fetch, finish, placeholder card, credits, cleanup; no network, no key.
- Package build (`build_asset_hub.py`: the tests first, then the zip and the Inno Setup installer).
