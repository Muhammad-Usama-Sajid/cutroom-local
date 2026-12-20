# Map data for animated documentary maps

Written 14 November 2026 for plan version 2, Phase C "Animated documentary maps". The module is `maps.py`
(command `map.insert`); the dialog is `generator_dialogs.MapDialog` (Picture and Motion > Map...).

## The file

| | |
| --- | --- |
| Data | Natural Earth 1:110m Cultural Vectors, Admin 0 - Countries (177 countries) |
| File in Cutroom | `resources/maps/ne_110m_admin_0_countries.geojson` (838 726 bytes, kept byte for byte) |
| Downloaded from | https://raw.githubusercontent.com/nvkelso/natural-earth-vector/v5.1.2/geojson/ne_110m_admin_0_countries.geojson |
| Repository | https://github.com/nvkelso/natural-earth-vector (the official Natural Earth vector repository) |
| Release tag | `v5.1.2` (commit `f1890d9f152c896d250a77557a5751a93d494776`), the newest tag on 14 November 2026 |
| SHA-256 | `6866c877d39cba9c357620878839b336d569f8c662d3cfab4cb1dbe2d39c977f` |
| Licence | Public domain: "All versions of Natural Earth raster + vector map data found on this website are in the public domain" (https://www.naturalearthdata.com/about/terms-of-use/). No credit is required; Cutroom credits it here and in the module. |
| Downloaded | once, on 14 November 2026, by the C17 helper. Cutroom never downloads it at run time and the tests never use the network. |

### The sharper 1:50m file (question 142, the owner's decision 62)

| | |
| --- | --- |
| Data | Natural Earth 1:50m Cultural Vectors, Admin 0 - Countries (242 countries and territories, 1 620 outer rings, 99 432 points) |
| File in Cutroom | `resources/maps/ne_50m_admin_0_countries.geojson` (3 083 490 bytes, kept byte for byte, one LF at the end) |
| Downloaded from | https://raw.githubusercontent.com/nvkelso/natural-earth-vector/v5.1.2/geojson/ne_50m_admin_0_countries.geojson |
| Release tag | `v5.1.2` (commit `f1890d9f152c896d250a77557a5751a93d494776`, checked with `git ls-remote` on 14 November 2026) |
| SHA-256 | `3e458fc036ad0a66411f2c1e6cac49c5d7bfb81cb1123bc513b22511a2b7fdeb` (`maps.DETAIL_SHA256`) |
| Licence | Public domain, as above |
| Downloaded | once, on 14 November 2026, by the Q4b helper. Never at run time; the tests never use the network. |

How it is used: `maps.uses_detail(bbox)` - a map whose whole view (start and end framing together) is at most
`DETAIL_MAX_SPAN` = 60 degrees each way (longitude times the cosine of the middle latitude, and latitude) is drawn
from the 1:50m file: the Hejaz, Arabia, the Middle East and South Asia presets. Wider maps (the Muslim world, the
whole world) keep the 1:110m file, which is enough at that scale and keeps the map light. On a 1:50m map each
country ring is cut to the picture (`maps.clip_ring`, a Sutherland-Hodgman cut 2 % outside the picture), so the
256 points a path may hold are spent on the coast that is seen. Measured on 14 November 2026 (16:9, a pin on
Makkah): Arabia 42 shapes and 2 626 points (1:110m: 23 and 837), the Middle East 129 and 7 919 (59 and 2 701), the
Hejaz 5 and 171 points all inside the picture (the 1:110m Hejaz map has only a few of its 314 points inside it).
It also has small countries the 1:110m file lacks (Bahrain, the Maldives, Singapore); `maps.find_country` looks
in the 1:110m file first, then in the 1:50m one. The 1:50m file has "Siachen Glacier" (code KAS) as its own
disputed area; Cutroom writes no country names on a map, so it is drawn as an unnamed shape (decision 42).

The 1:110m file was already under 1 MB, so it was not simplified or rounded: it is the release file unchanged, which
keeps the checksum comparable with the release. It holds the English names and also `NAME_AR` (Arabic) and
`NAME_UR` (Urdu) for every country, so `maps.find_country` finds "پاکستان" and "العراق" as well as "Pakistan".

## How it is checked

`maps.load_countries()` reads the file's bytes, turns CRLF into LF, takes the SHA-256 and compares it with
`maps.DATA_SHA256` before anything is parsed. A changed or missing file gives a plain message ("Reinstall
Cutroom Local to restore it") and no map is made. CRLF is read as LF because this repository has
`core.autocrlf=true`: a checkout may turn the file's one newline (at its end) into CRLF. A line
`resources/maps/*.geojson binary` in `.gitattributes` would make that unnecessary (not added: that file is shared).
The installer already bundles the whole `resources` folder (build_installer.py `--add-data`).

## What the projection is

Equirectangular (plate carrée) with a standard parallel: x = (longitude - middle longitude) x cos(middle latitude)
x k, y = -(latitude - middle latitude) x k, the middle being the middle of everything the camera ever shows. It
was chosen over Mercator because the maps are regional (Arabia, the Middle East, South Asia): with the standard
parallel in the region, shapes there look right and nothing far north is blown up; lines of latitude stay
straight and evenly spaced, so routes and pins are easy to check. Known cities land on the pixels the formula
gives (tests/test_maps.py, ProjectionTests).

## Limits worth knowing

- 1:110m is a world-scale data set: zoomed to the Hejaz (Makkah to Madinah), its coasts looked coarse. Since 14
  November 2026 small regions use the 1:50m file (above). The 1:10m file was not taken (many times larger; not needed at video sizes).
- Natural Earth draws borders "de facto" (as they are controlled on the ground). Disputed areas such as Kashmir
  and the borders of Palestine follow Natural Earth's choice, not any one country's view. Natural Earth publishes
  "point of view" files (for example for Pakistan) at 1:10m only. Cutroom never writes country names on the map;
  only the owner's pins carry words.
- Only the outer ring of each polygon is drawn (the one hole in the file is ignored), at most 160 country rings a
  map (the smallest dropped first on a world map), 256 points a ring.
- The camera enlarges the map drawn for the widest view, at most 4 times, so the end of a big move is a little
  soft at the coasts; routes, pins and labels are drawn sharp at the final framing.
