# Motion asset library

`motion_assets.py` (OWNER_REQUESTS 102, 15 November 2026). Ready-made, professional motion assets that the local
model **picks and fills** - it never designs an animation from scratch. Every asset is free to use on a monetised
channel, comes from a pinned source and is checked against its SHA-256.

## What is in it (catalog of 15 November 2026: 16 911 assets)

| Category | Assets | Where from |
| --- | --- | --- |
| icon | 14 622 | Tabler, Material Symbols, Fluent, Lucide, Phosphor, Iconoir (static SVG, flag `icon_svg`: Cutroom animates them); useAnimations and Drift status icons (Lottie) |
| arrow | 1 076 | the icon sets' arrows, Drift callout arrows, useAnimations arrows |
| sfx | 364 | Kenney sound packs (338), Freesound CC0 (26); 131 tonal ones flagged `borderline` |
| accent | 218 | Drift call-to-action, broadcast, app frames, seasonal; HyperFrames components |
| light_leak | 158 | Kenney Light Masks (152), HyperFrames light effects (6) |
| particles | 110 | Kenney Particle Pack (67), Drift bursts and rains (42), HyperFrames confetti |
| lower_third | 90 | Drift (text-free, with text slots) |
| transition | 86 | Drift (60), HyperFrames (26) |
| callout | 68 | Drift |
| infographic | 54 | Drift |
| scene | 28 | HyperFrames blocks |
| caption_style | 20 | HyperFrames text effects |
| font | 17 | Google Fonts (OFL): Scheherazade New, Lateef, Reem Kufi, Marhey, Lalezar, Rakkas, Kufam |

The catalog ships with Cutroom (`resources/motion_assets/catalog.json`, one record a line), so search works with no
network. A record: `id` ("source:name"), `source`, `name`, `category`, `tags`, `file` (inside its source), `sha256`,
`size`, `format` (lottie, svg, png, html, ogg, mp3, ttf), `duration_ms` (0 = still), `width` / `height` / `aspect`,
`colour_slots`, `text_slots` (Drift's text areas, HyperFrames' text variables), `flags`, `description`, and for some
`extra_files` (a HyperFrames item's script, a font's OFL.txt) or `licence` (an item's own). Fields a source shares
(`SOURCE_DEFAULTS`) are left out of each record and filled in on load.

Flags: `brand` (YouTube / Instagram buttons only, for the owner's own call to action - searched only when asked),
`borderline` (tonal sounds - searched only when asked), `icon_svg`, `loop`, `cta`, `text_layer` (a Lottie with
words inside: Lottie words break for Urdu and Cutroom's Lottie path does not draw them, so text-free assets come
first and words are drawn by the overlay engine), `accent_only` and `never_verse` (fonts; Quran verses keep Amiri
Quran).

## Sources and licences

| Source | Licence | Pinned by | How it is fetched | Credit |
| --- | --- | --- | --- | --- |
| Drift-Assets (CutWire Studios) | CC0-1.0 | git 769f1e25 + SHA-256 per file | raw.githubusercontent.com, one file | none |
| useAnimations | MIT | icons.json of 2026-10-11 + SHA-256 per file | useanimations.com/icons/<id>.json | optional |
| Tabler Icons | MIT | npm @tabler/icons 3.52.0 (archive SHA-256) | one 1.3 MB archive, then offline | none |
| Material Symbols | Apache-2.0 | npm @material-symbols/svg-400 0.49.0 | one 1.9 MB archive | none |
| Phosphor | MIT | npm @phosphor-icons/core 2.1.1 | one 1.4 MB archive | none |
| Lucide | ISC | npm lucide-static 1.73.0 | one 7.4 MB archive | none |
| Iconoir | MIT | npm iconoir 7.12.2 | one 0.8 MB archive | none |
| Fluent System Icons | MIT | npm @fluentui/svg-icons 1.1.346 | one 2.8 MB archive | none |
| Kenney Particle Pack / Light Masks | CC0-1.0 | zip SHA-256 | kenney.nl's own download link, 15 MB each | none |
| Kenney UI Audio, Interface Sounds, Impact Sounds, RPG Audio, Casino Audio | CC0-1.0 | zip SHA-256 | kenney.nl, under 1 MB each | none |
| Freesound (26 CC0 sounds) | CC0-1.0 | copied once, SHA-256 per file | ships in resources/motion_assets/freesound | none |
| Google Fonts (7 families) | OFL-1.1 | git cc39c4c2 + SHA-256 per file | raw.githubusercontent.com, with OFL.txt | none |
| HyperFrames registry (HeyGen) | Apache-2.0 (item's own when named) | git b5f5ab36 + SHA-256 per file | raw.githubusercontent.com, with extra files | none |
| Pixabay / Pexels | Pixabay Content License / Pexels License | - | on demand with the owner's own key | Pexels: "Video by <creator> on Pexels" |

Left out on purpose: HyperFrames items that load GSAP (328 of 448, among them all 11 `lt-*` lower thirds and
the title cards) and brand look-alikes; Drift memes, emoji faces and gaming; Lordicon, LottieFiles, Sonniss, Mixkit and Zapsplat are
**by hand only** (`motion.asset_import`: the owner downloads the file and names its source, licence and credit);
never, not even by hand: BBC RemArc sounds, CLE word lists, Mixkit Restricted clips. Cutroom never calls
Freesound's API and never browses LottieFiles.

## The content filter

`blocked_reason()` keeps out emoji faces, memes, people and animals, musical things (instruments, music notes,
visualisers), alcohol, gambling, weapons, pork, smoking, romance, other religions' festivals and symbols, and brand
logos (YouTube and Instagram stay, flagged `brand`). Words that are often innocent in a tag ("cross" on a close
button, "bullet" on a list) are checked in the asset's name only; the icon sets' loose tags are not checked at all.
Questions 179-180 in QUESTIONS/OPEN.md hold the defaults the owner may change.

## Commands

- `motion.assets_search` (read-only, for planners): words and a category; spoken words find symbols through
  `KEYWORDS` (English, Roman Urdu and Urdu: family, namaz, sabr, noor, مسجد ...). `online: true` adds Pexels /
  Pixabay clips with the owner's key.
- `motion.asset_fetch` (planners and the owner): one asset into the cache; offline after the first time.
- `motion.asset_import` (owner-only; belongs in `auto_plan.NOT_FOR_MODELS`): a file he downloaded by hand.

The command examples use the `motion_assets` fixture (`command_fixtures.motion_assets`): the shipped catalog plus
two tiny CC0 test assets written for Cutroom (`TEST_ASSETS`), a temporary cache and no network.

## The cache

`<data>/motion-assets/`: `files/<source>/` (the assets; with extra files in `files/<source>/<name>/`),
`archives/` (a source's pinned archive, kept so later icons of that set need no network), `licences/<source>.txt`
(the terms and the licence file), `installed.json` (what is here, with its SHA-256), `own.json` (files imported by
hand), `stock_seen.json` (stock answers, kept 24 hours). A download whose bytes differ from the record is refused
and nothing is kept.

The data folder: `motion_assets.configure(data_dir)` (the window should call it at start); otherwise the open
window's (ai_local's folder) or a headless run's (its template library's folder) or `CUTROOM_DATA_DIR`.

## Starter pack

`STARTER_PACK`: 45 small assets (16 Tabler icons, 7 useAnimations icons, 16 Drift lower thirds / callouts /
arrows / transitions / infographics / accents, 2 HyperFrames light effects, 4 Freesound sounds). Measured on
15 November 2026 on the owner's PC: **3.25 MB in 25.5 s** (4 downloads at a time); a second run 0.5 s, all from the
cache. `python motion_assets.py --starter-pack <data folder>`.

## Credits for Publishing

`motion_assets.credit_lines(project, data_folder)` gives the credit lines of the cached assets a project uses
(Pexels clips, Lordicon / Zapsplat files imported by hand). Publishing adds them in `credits_lines`
(extensions/publishing/publishing.py), after the sound credits:

```python
        try:
            import motion_assets
            folder = core_data_dir(view)
            if folder is not None:
                lines += [line for line in motion_assets.credit_lines(view.project(), folder) if line not in lines]
        except ImportError:
            pass
```

## Building the catalog

`python motion_assets.py --build-catalog <work folder>` rebuilds `catalog.json` from a work folder holding:
`drift_meta.json` (each Drift `lottie/<category>/<id>/asset.json` and the SHA-256 of every variant's Lottie at the
pinned commit), `useanimations_icons.json` (useanimations.com/icons.json) and `useanimations_meta.json` (SHA-256 of
each icon's JSON), the npm archives named as in `SOURCES` (Tabler, Material, Phosphor, Lucide, Iconoir, Fluent),
the seven Kenney zips, `hyperframes/registry` (a checkout at the pinned commit), `fonts/ofl/...` (the font files and
OFL.txt at the pinned commit) and `freesound_manifest.json` (the copied sounds: id, user, title, kind, page,
file, SHA-256). Each archive is checked against its pinned SHA-256 before it is read.
