"""Animated documentary maps (plan v2 Phase C "Animated documentary maps"): countries, routes that draw themselves,
pins with Urdu / Arabic / English labels and a camera move - for journeys and historical places in Bayans and
documentaries - as instances of template format version 2 (template_format.py), drawn by Cutroom's own engine.

A map is data: the visible region (a preset such as "arabia", a box [west, south, east, north] in degrees, or the
countries to frame), the highlighted countries with their colours (Brand Kit roles), the pins (a place from the
small list PLACES, or a latitude / longitude with a label), the routes (a list of stops, drawn along the great
circle or straight) and the camera move (from the region to the route and pins, or to a box or countries, eased
with a motion preset). map_spec() checks the data in plain words; map_template() makes the template.

How it is drawn: an equirectangular projection whose standard parallel is the middle latitude of everything the
camera ever shows (shapes look right near the middle of the map; this is not Mercator, so far-north countries are
not blown up). Every country ring in view is a path layer (its fill and its border) inside one layer group "Map";
the group's Transform keys are the camera (anchor, position and scale keyed with the chosen easing preset, so the
picture glides from the start framing to the end framing). The camera only zooms in from the widest framing (the
map is drawn once for the widest view and enlarged), at most MAX_ZOOM times so it stays sharp. Routes, pins and
labels are drawn in screen space after the camera has settled, so they stay sharp: a route is a path whose nodes
travel along it (path keyframes, the front reaching each stop at its eased time - "a route that draws itself"),
every pin pops in (a Transform scale key with the "Back-out" preset) when the route reaches it, and its label (text
with an outline, shaped right to left by Qt like every title) fades in with it.

Labels are in English unless Urdu or Arabic is asked for (DEFAULT_LANGUAGE, the owner's decision 46). Urdu labels
and the title of an Urdu map use Noto Nastaliq Urdu (fonts.py; decision 43) in taller boxes; the Brand Kit's
heading font is not put over them (a Latin heading font has no Nastaliq).

The country shapes are Natural Earth's Admin 0 countries (public domain), bundled in resources/maps and checked
against their SHA-256 every time they are read (docs/research/maps.md). Nothing is downloaded at run time. A map of
a small region (at most DETAIL_MAX_SPAN degrees each way: Arabia, the Hejaz, the Middle East, South Asia) is drawn
from the sharper 1:50m file, with every country cut to the picture so its points are spent where they are seen
(question 142, the owner's decision 62); a wider map (the Muslim world, the whole world) from the 1:110m file.

The Islamic rules: maps of places and journeys are fine; a map never depicts people; holy places (Makkah, Madinah,
Al-Quds) are shown only as named pins - no picture, icon or generated image is ever placed for any pin (a pin with
a picture is refused).
"""

from __future__ import annotations

from copy import deepcopy
import hashlib
import json
import math
from pathlib import Path
import re

from chart_generator import (Builder, canvas, color_param, digest_id, duration_param, finish, font_param,
                             insert_generated, text_param)
from effects import EFFECT_SPECS, Effect, Graphic, Keyframe
import fonts
from project import MAX_TIME_MS, Clip, Source, Track
from template_format import MAX_DURATION_MS, aspect_of

# ----------------------------------------------------------------------------- the bundled data
DATA_FILE = Path(__file__).resolve().parent / "resources" / "maps" / "ne_110m_admin_0_countries.geojson"
DATA_URL = ("https://raw.githubusercontent.com/nvkelso/natural-earth-vector/v5.1.2/geojson/"
            "ne_110m_admin_0_countries.geojson")
DATA_TAG = "v5.1.2"
# SHA-256 of the file as downloaded (LF line endings). Line endings are read as LF before hashing, so a Git checkout
# that turned the one newline into CRLF still matches.
DATA_SHA256 = "6866c877d39cba9c357620878839b336d569f8c662d3cfab4cb1dbe2d39c977f"
# The sharper 1:50m file of the same release (3 083 490 bytes, 242 countries and territories), downloaded once on
# 14 November 2026 (question 142); checked the same way.
DETAIL_FILE = Path(__file__).resolve().parent / "resources" / "maps" / "ne_50m_admin_0_countries.geojson"
DETAIL_URL = ("https://raw.githubusercontent.com/nvkelso/natural-earth-vector/v5.1.2/geojson/"
              "ne_50m_admin_0_countries.geojson")
DETAIL_SHA256 = "3e458fc036ad0a66411f2c1e6cac49c5d7bfb81cb1123bc513b22511a2b7fdeb"
DETAIL_MAX_SPAN = 60.0  # Degrees (longitude times the cosine of the middle latitude, and latitude): 1:50m up to this.
LICENCE ="Natural Earth - public domain (https://www.naturalearthdata.com/about/terms-of-use/)"

# ----------------------------------------------------------------------------- limits and looks
MAX_PINS = 12
MAX_ROUTES = 4
MAX_STOPS = 12          # Stops of one route.
MAX_HIGHLIGHT = 6
MAX_SHAPES = 160        # Country rings drawn; the smallest go first when a world map has more.
MAX_TARGETS = 40        # A template parameter changes at most this many layers (template_format).
MAX_ROUTE_NODES = 40    # Nodes of one drawn route (its draw-on keyframes hold one copy of them per node).
MAX_ZOOM = 4.0          # The camera enlarges the map drawn for the widest view at most this much.
MAX_LABEL = 60
DEFAULT_DURATION_MS = 8000
ROUTE_MS = 3000         # One route draws itself over this long.
CAMERA_MS = 2500        # The camera move takes this long ...
CAMERA_DELAY_MS = 400   # ... after the first framing has been seen this long.
POP_MS = 450            # A pin pops in over this long.
LABEL_FADE_MS = 250
PIN_STAGGER_MS = 250    # Pins that are not on a route come in this far apart.
ROUTE_GAP_MS = 300      # The next route starts this long after the last one.
HOLD_MS = 1000          # The finished map stays at least this long.
ROUTE_KINDS = ("great_circle", "straight")
LANGUAGES = ("ur", "ar", "en")
DEFAULT_LANGUAGE = "en"   # Place names in English unless asked (the owner's decision 46, 14 November 2026).
CAMERA_EASINGS = ("Move", "Ease In / Out", "Ease Out", "Ease", "Linear", "Enter")
SEA = "#0f2236"
LAND = "#2b3f55"
BORDER = "#7d93ad"
# The looks: (sea, land, borders). The land and border colours are part of the map's data (a world map has more
# country shapes than one template parameter may change); the sea, highlights, route, pins and labels are values.
STYLES = {"dark": (SEA, LAND, BORDER), "light": ("#a9c7de", "#efe6d2", "#8a7a5a")}
ROUTE = "#ffd400"
PIN = "#e4572e"
TEXT = "#ffffff"
OUTLINE = "#000000"
FONT = "Segoe UI"
URDU_FONT = fonts.URDU_FONT   # Urdu labels and title: Noto Nastaliq Urdu, which ships with Cutroom (decision 43).
LINE = 1.6                # A label's box is this many font sizes high ...
NASTALIQ_LINE = 2.4       # ... and this many in Nastaliq, whose letters reach far above and below the line.
HIGHLIGHTS = ("#3f8f5f", "#c9a227", "#b5523b", "#6a5acd", "#2a9d8f", "#d17a22")
# Presets of the visible region: [west, south, east, north] in degrees.
REGIONS = {
    "arabia": [34.0, 12.0, 60.0, 33.0],
    "hejaz": [36.0, 19.0, 43.5, 27.0],
    "middle_east": [24.0, 10.0, 64.0, 42.0],
    "south_asia": [60.0, 5.0, 98.0, 37.0],
    "muslim_world": [-20.0, -12.0, 130.0, 50.0],
    "world": [-180.0, -58.0, 180.0, 84.0],
}
REGION_NAMES = {"arabia": "Arabia", "hejaz": "Hejaz (Makkah and Madinah)", "middle_east": "The Middle East",
                "south_asia": "South Asia", "muslim_world": "The Muslim world", "world": "The whole world"}
# A small list of places for pins and route stops: key -> (latitude, longitude, English, Urdu, Arabic, holy).
PLACES = {
    "makkah": (21.4225, 39.8262, "Makkah", "مکہ مکرمہ", "مكة المكرمة", True),
    "madinah": (24.4672, 39.6111, "Madinah", "مدینہ منورہ", "المدينة المنورة", True),
    "al_quds": (31.7767, 35.2345, "Al-Quds (Jerusalem)", "بیت المقدس", "القدس", True),
    "taif": (21.2703, 40.4158, "Taif", "طائف", "الطائف", False),
    "badr": (23.7800, 38.7900, "Badr", "بدر", "بدر", False),
    "jeddah": (21.4858, 39.1925, "Jeddah", "جدہ", "جدة", False),
    "karbala": (32.6160, 44.0249, "Karbala", "کربلا", "كربلاء", False),
    "najaf": (32.0259, 44.3462, "Najaf", "نجف", "النجف", False),
    "kufa": (32.0347, 44.4011, "Kufa", "کوفہ", "الكوفة", False),
    "baghdad": (33.3152, 44.3661, "Baghdad", "بغداد", "بغداد", False),
    "basra": (30.5085, 47.7804, "Basra", "بصرہ", "البصرة", False),
    "damascus": (33.5138, 36.2765, "Damascus", "دمشق", "دمشق", False),
    "cairo": (30.0444, 31.2357, "Cairo", "قاہرہ", "القاهرة", False),
    "istanbul": (41.0082, 28.9784, "Istanbul", "استنبول", "إسطنبول", False),
    "tehran": (35.6892, 51.3890, "Tehran", "تہران", "طهران", False),
    "mashhad": (36.2605, 59.6168, "Mashhad", "مشہد", "مشهد", False),
    "kabul": (34.5553, 69.2075, "Kabul", "کابل", "كابل", False),
    "samarkand": (39.6270, 66.9750, "Samarkand", "سمرقند", "سمرقند", False),
    "bukhara": (39.7681, 64.4556, "Bukhara", "بخارا", "بخارى", False),
    "karachi": (24.8607, 67.0011, "Karachi", "کراچی", "كراتشي", False),
    "lahore": (31.5204, 74.3587, "Lahore", "لاہور", "لاهور", False),
    "islamabad": (33.6844, 73.0479, "Islamabad", "اسلام آباد", "إسلام آباد", False),
    "multan": (30.1575, 71.5249, "Multan", "ملتان", "ملتان", False),
    "delhi": (28.6139, 77.2090, "Delhi", "دہلی", "دلهي", False),
    "ajmer": (26.4499, 74.6399, "Ajmer", "اجمیر", "أجمير", False),
    "bareilly": (28.3670, 79.4304, "Bareilly", "بریلی", "بريلي", False),
    "dhaka": (23.8103, 90.4125, "Dhaka", "ڈھاکہ", "دكا", False),
    "cordoba": (37.8882, -4.7794, "Cordoba", "قرطبہ", "قرطبة", False),
}
_ALIASES = {"mecca": "makkah", "makka": "makkah", "makkah al-mukarramah": "makkah", "medina": "madinah",
            "madina": "madinah", "madinah al-munawwarah": "madinah", "jerusalem": "al_quds", "quds": "al_quds",
            "al quds": "al_quds", "al-quds": "al_quds", "bait ul maqdis": "al_quds", "baitul maqdis": "al_quds",
            "ta'if": "taif", "jedda": "jeddah", "jiddah": "jeddah", "dehli": "delhi", "new delhi": "delhi",
            "constantinople": "istanbul", "cordova": "cordoba", "qurtuba": "cordoba"}
# Pin keys a map accepts; anything else (a picture, an icon, a figure) is refused by the rules above.
PIN_KEYS = {"lat", "lon", "label", "place"}
PICTURE_RULE = ("Map pins are named points only: no picture, icon or image is placed on a map (people are never "
                "drawn, and holy places are shown only as named pins).")

_COUNTRIES: dict[str, list] = {}


# ----------------------------------------------------------------------------- loading the countries
def file_digest(path: str | Path) -> str:
    """SHA-256 of the data file with its line endings read as LF (see DATA_SHA256)."""
    data = Path(path).read_bytes().replace(b"\r\n", b"\n")
    return hashlib.sha256(data).hexdigest()


def load_countries(path: str | Path = DATA_FILE, sha256: str = DATA_SHA256) -> list[dict]:
    """The countries of the bundled Natural Earth file, after checking its SHA-256: [{"code" (ADM0_A3), "name",
    "name_ar", "name_ur", "aliases", "rings": [[(lon, lat), ...], ...], "bbox": (west, south, east, north)}].
    Read once per file; ValueError in plain words when the file is missing, changed or broken."""
    key = str(Path(path).resolve())
    if key in _COUNTRIES:
        return _COUNTRIES[key]
    try:
        found = file_digest(path)
    except OSError as error:
        raise ValueError(f"The map data file {Path(path).name} could not be read ({error}). Reinstall Cutroom "
                         "Local to restore it.") from error
    if found != sha256:
        raise ValueError(f"The map data file {Path(path).name} has changed (its checksum does not match), so it is "
                         "not used. Reinstall Cutroom Local to restore it.")
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        features = data["features"]
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise ValueError(f"The map data file {Path(path).name} could not be read as GeoJSON.") from error
    countries = []
    for feature in features:
        properties = feature.get("properties") or {}
        geometry = feature.get("geometry") or {}
        kind, coordinates = geometry.get("type"), geometry.get("coordinates") or []
        polygons = coordinates if kind == "MultiPolygon" else [coordinates] if kind == "Polygon" else []
        rings = [[(float(lon), float(lat)) for lon, lat in polygon[0]] for polygon in polygons if polygon]
        if not rings:
            continue
        lons = [lon for ring in rings for lon, _lat in ring]
        lats = [lat for ring in rings for _lon, lat in ring]
        code = str(properties.get("ADM0_A3") or properties.get("ISO_A3") or "").upper()
        aliases = {str(properties.get(name) or "").strip().casefold()
                   for name in ("NAME", "NAME_LONG", "ADMIN", "NAME_EN", "NAME_AR", "NAME_UR", "SOVEREIGNT",
                                "FORMAL_EN", "ABBREV", "ISO_A3", "ADM0_A3")}
        aliases.discard("")
        aliases.discard("-99")
        countries.append({"code": code, "name": str(properties.get("NAME") or code),
                          "name_ar": str(properties.get("NAME_AR") or ""),
                          "name_ur": str(properties.get("NAME_UR") or ""), "aliases": aliases, "rings": rings,
                          "bbox": (min(lons), min(lats), max(lons), max(lats)),
                          "ring_lats": [(min(lat for _lon, lat in ring), max(lat for _lon, lat in ring))
                                        for ring in rings]})
    if not countries:
        raise ValueError(f"The map data file {Path(path).name} holds no countries.")
    _COUNTRIES[key] = countries
    return countries


def find_country(name, countries: list | None = None) -> dict:
    """A country by its English, Urdu or Arabic name or its three-letter code (any case). Without ``countries``
    the 1:110m file is searched first, then the 1:50m one (it also has small countries such as Bahrain and the
    Maldives; they are drawn on maps of small regions)."""
    wanted = str(name or "").strip().casefold()
    if not wanted:
        raise ValueError("Give a country's name (English, Urdu or Arabic) or its three-letter code.")
    lists = [countries] if countries else [load_countries(), load_countries(DETAIL_FILE, DETAIL_SHA256)]
    for found in lists:
        for country in found:
            if wanted == country["code"].casefold() or wanted in country["aliases"]:
                return country
    raise ValueError(f"No country named '{str(name)[:60]}' on the map. Write its English name (\"Saudi Arabia\") "
                     "or its three-letter code (\"SAU\").")


# ----------------------------------------------------------------------------- places, pins and stops
def _place_key(name) -> str | None:
    text = re.sub(r"\s+", " ", str(name or "").strip()).casefold()
    if not text:
        return None
    key = text.replace(" ", "_")
    if key in PLACES:
        return key
    if text in _ALIASES:
        return _ALIASES[text]
    for key, (_lat, _lon, english, urdu, arabic, _holy) in PLACES.items():
        if text in (english.casefold(), urdu, arabic):
            return key
    return None


def place(name) -> dict | None:
    """A place of PLACES by any of its names: {"key", "lat", "lon", "en", "ur", "ar", "holy"}; None when unknown."""
    key = _place_key(name)
    if key is None:
        return None
    lat, lon, english, urdu, arabic, holy = PLACES[key]
    return {"key": key, "lat": lat, "lon": lon, "en": english, "ur": urdu, "ar": arabic, "holy": holy}


def _coordinate(value, what: str, low: float, high: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) \
            or not low <= value <= high:
        raise ValueError(f"{what} is a number from {low:g} to {high:g} degrees.")
    return round(float(value), 5)


def _near_holy(lat: float, lon: float) -> dict | None:
    for key, (plat, plon, *_rest, holy) in PLACES.items():
        if holy and abs(plat - lat) < 0.05 and abs(plon - lon) < 0.05:
            return place(key)
    return None


def resolve_pin(value, language: str = DEFAULT_LANGUAGE) -> dict:
    """One pin as {"lat", "lon", "label", "holy"}: a place name ("Makkah", "مدینہ منورہ"), or {"place": name,
    "label": optional}, or {"lat", "lon", "label"}. Any other key - a picture, icon or figure - is refused
    (PICTURE_RULE). A holy place always keeps a name."""
    if isinstance(value, str):
        value = {"place": value}
    if not isinstance(value, dict):
        raise ValueError("A pin is a place name or {\"lat\", \"lon\", \"label\"}.")
    extra = set(value) - PIN_KEYS
    if extra:
        raise ValueError(f"{PICTURE_RULE} (This pin also has: {', '.join(sorted(map(str, extra)))[:80]}.)")
    label = value.get("label")
    if label is not None and not isinstance(label, str):
        raise ValueError("A pin's label is text.")
    label = re.sub(r"\s+", " ", label or "").strip()[:MAX_LABEL]
    if value.get("place") not in (None, ""):
        found = place(value["place"])
        if found is None:
            raise ValueError(f"'{str(value['place'])[:40]}' is not in the list of places. Give its latitude and "
                             "longitude instead (\"Label; 21.42; 39.83\").")
        lat, lon = found["lat"], found["lon"]
        label = label or found[language if language in LANGUAGES else "en"]
        holy = found["holy"]
        name = found["en"]
    else:
        lat = _coordinate(value.get("lat"), "A pin's latitude", -90, 90)
        lon = _coordinate(value.get("lon"), "A pin's longitude", -180, 180)
        near = _near_holy(lat, lon)
        holy = near is not None
        name = near["en"] if near else ""
        if holy and not label:
            label = near[language if language in LANGUAGES else "en"]
    return {"lat": lat, "lon": lon, "label": label, "holy": holy, "place": name}


def resolve_stop(value) -> tuple[float, float]:
    """A route stop as (lat, lon): a place name, [lat, lon] or {"lat", "lon"}."""
    if isinstance(value, str):
        found = place(value)
        if found is None:
            raise ValueError(f"The route stop '{value[:40]}' is not in the list of places. Give it as "
                             "[latitude, longitude].")
        return found["lat"], found["lon"]
    if isinstance(value, dict):
        if set(value) - {"lat", "lon", "label", "place"}:
            raise ValueError("A route stop is a place name, [latitude, longitude] or {\"lat\", \"lon\"}.")
        if value.get("place"):
            return resolve_stop(str(value["place"]))
        value = [value.get("lat"), value.get("lon")]
    if isinstance(value, (list, tuple)) and len(value) == 2:
        return (_coordinate(value[0], "A route stop's latitude", -90, 90),
                _coordinate(value[1], "A route stop's longitude", -180, 180))
    raise ValueError("A route stop is a place name, [latitude, longitude] or {\"lat\", \"lon\"}.")


def parse_pin_line(line: str):
    """One line of the Map dialog's pins: a place name ("Makkah") or "Label; latitude; longitude" (commas work
    too). Returns what resolve_pin takes; ValueError in plain words."""
    text = line.strip()
    if place(text) is not None:
        return text
    parts = [part.strip() for part in re.split(r"[;,،]", text)]
    if len(parts) >= 3:
        try:
            lat, lon = float(parts[-2]), float(parts[-1])
        except ValueError:
            lat = lon = None
        if lat is not None:
            return {"label": ", ".join(parts[:-2]).strip()[:MAX_LABEL], "lat": lat, "lon": lon}
    raise ValueError(f"\"{text[:40]}\" is not a known place. Write a place from the list or \"Label; latitude; "
                     "longitude\" (\"Ghar-e-Hira; 21.4576; 39.8592\").")


def parse_route_line(line: str) -> list:
    """One line of the Map dialog's routes: stops separated by ">" ("Makkah > Madinah"); a stop is a place name
    or "latitude, longitude"."""
    stops = []
    for part in re.split(r"\s*(?:->|>|→)\s*", line.strip()):
        if not part:
            continue
        numbers = re.fullmatch(r"\s*(-?\d+(?:\.\d+)?)\s*[,; ]\s*(-?\d+(?:\.\d+)?)\s*", part)
        stops.append([float(numbers.group(1)), float(numbers.group(2))] if numbers else part)
    if len(stops) < 2:
        raise ValueError(f"A route needs at least two stops, written \"Makkah > Madinah\" (line \"{line[:40]}\").")
    return stops


# ----------------------------------------------------------------------------- the projection
class Projection:
    """Equirectangular projection (plate carrée with a standard parallel): x grows with longitude times the
    cosine of the middle latitude, y with latitude; ``bbox`` [west, south, east, north] fits the width x height
    canvas, centred, with ``margin`` (a share of the canvas) left free on every side."""

    def __init__(self, bbox, width: int, height: int, margin: float = 0.0):
        west, south, east, north = bbox
        self.width, self.height = float(width), float(height)
        self.lon_c, self.lat_c = (west + east) / 2, (south + north) / 2
        self.cos = max(0.2, math.cos(math.radians(self.lat_c)))
        usable = max(0.05, 1 - 2 * margin)
        span_x, span_y = max(1e-6, (east - west) * self.cos), max(1e-6, north - south)
        self.k = min(self.width * usable / span_x, self.height * usable / span_y)  # Pixels per degree of latitude.

    def pixel(self, lat: float, lon: float) -> tuple[float, float]:
        """The canvas pixel of (lat, lon); the longitude is taken as the one of lon + n * 360 nearest to the
        map's middle."""
        lon = _unwrap(lon, self.lon_c)
        return (self.width / 2 + (lon - self.lon_c) * self.cos * self.k, self.height / 2 - (lat - self.lat_c) * self.k)

    def trace(self, points) -> list[tuple[float, float]]:
        """Canvas pixels of a line of (lat, lon) points kept in one piece: each longitude is taken nearest to the
        one before it (a ring or route that crosses the 180th meridian is not cut across the whole map)."""
        found, previous = [], self.lon_c
        for lat, lon in points:
            previous = _unwrap(lon, previous)
            found.append((self.width / 2 + (previous - self.lon_c) * self.cos * self.k,
                          self.height / 2 - (lat - self.lat_c) * self.k))
        return found

    def rect(self, bbox) -> tuple[float, float, float, float]:
        """(left, top, right, bottom) canvas pixels of a [west, south, east, north] box."""
        west, south, east, north = bbox
        x0, y0 = self.pixel(north, west)
        _x, y1 = self.pixel(south, west)
        return x0, y0, x0 + (east - west) * self.cos * self.k, y1


def _unwrap(lon: float, reference: float) -> float:
    """lon + n * 360 nearest to ``reference``."""
    if abs(lon - reference) <= 180:
        return lon
    return reference + ((lon - reference + 180.0) % 360.0) - 180.0


def _bbox_of(points, margin: float, least: float = 1.5) -> list[float]:
    """[west, south, east, north] around (lat, lon) points, grown by ``margin`` of its size on each side and to
    at least ``least`` degrees each way (one pin is not a zoom to a point)."""
    lats = [lat for lat, _lon in points]
    lons = [lon for _lat, lon in points]
    west, east, south, north = min(lons), max(lons), min(lats), max(lats)
    grow_x = max((east - west) * margin, (least - (east - west)) / 2, 0)
    grow_y = max((north - south) * margin, (least - (north - south)) / 2, 0)
    return [west - grow_x, max(-85.0, south - grow_y), east + grow_x, min(85.0, north + grow_y)]


def _bbox(value, what: str) -> list[float]:
    if (not isinstance(value, (list, tuple)) or len(value) != 4
            or any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in value)):
        raise ValueError(f"{what} is a box [west, south, east, north] in degrees.")
    west, south, east, north = (float(v) for v in value)
    if not (-180 <= west < east <= 180 and -90 <= south < north <= 90):
        raise ValueError(f"{what} needs west < east (-180 to 180) and south < north (-90 to 90).")
    return [west, max(-85.0, south), east, min(85.0, north)]


def _countries_bbox(names, margin: float) -> list[float]:
    boxes = [find_country(name)["bbox"] for name in names]
    corners = [(box[1], box[0]) for box in boxes] + [(box[3], box[2]) for box in boxes]
    return _bbox_of(corners, margin)


# ----------------------------------------------------------------------------- the map's data
def map_spec(region=None, frame_countries=None, highlight=None, pins=None, routes=None, camera_to="",
             route_kind: str = "great_circle", easing: str = "Move", language: str = DEFAULT_LANGUAGE,
             title: str = "", route_ms: int = ROUTE_MS, camera_ms: int = CAMERA_MS, style: str = "dark") -> dict:
    """The map's data checked and resolved (ValueError in plain words): {"start": box, "end": box or None,
    "highlight": [{"code", "name", "color"}], "pins": [...], "routes": [{"points": [(lat, lon), ...]}],
    "route_kind", "easing", "language", "title", "route_ms", "camera_ms", "style", "args": the arguments as
    given}."""
    import easing as easing_module
    if style not in STYLES:
        raise ValueError(f"The map's look is one of {', '.join(STYLES)}.")
    if language not in LANGUAGES:
        raise ValueError(f"The labels' language is one of {', '.join(LANGUAGES)} (Urdu, Arabic, English).")
    if route_kind not in ROUTE_KINDS:
        raise ValueError("A route is drawn along the great circle (\"great_circle\", the shortest way on the "
                         "globe) or \"straight\" on the map.")
    easing_module.preset_curve(easing)
    for value, what, low, high in ((route_ms, "The route's drawing time", 500, 20000),
                                   (camera_ms, "The camera move's time", 300, 20000)):
        if type(value) is not int or not low <= value <= high:
            raise ValueError(f"{what} is whole milliseconds from {low} to {high}.")
    if not isinstance(title, str):
        raise ValueError("The map's title is text.")
    pins = list(pins or [])
    routes = list(routes or [])
    highlight = list(highlight or [])
    if len(pins) > MAX_PINS:
        raise ValueError(f"A map shows at most {MAX_PINS} pins; keep the ones the story needs.")
    if len(routes) > MAX_ROUTES:
        raise ValueError(f"A map draws at most {MAX_ROUTES} routes.")
    if len(highlight) > MAX_HIGHLIGHT:
        raise ValueError(f"A map highlights at most {MAX_HIGHLIGHT} countries.")
    resolved_pins = [resolve_pin(pin, language) for pin in pins]
    resolved_routes = []
    for index, route in enumerate(routes, 1):
        stops = route.get("stops") if isinstance(route, dict) else route
        if not isinstance(stops, (list, tuple)) or not 2 <= len(stops) <= MAX_STOPS:
            raise ValueError(f"Route {index} needs 2 to {MAX_STOPS} stops (place names or [latitude, longitude]).")
        points = [resolve_stop(stop) for stop in stops]
        if all(point == points[0] for point in points):
            raise ValueError(f"Route {index} starts and ends at the same place; give two different stops.")
        resolved_routes.append({"points": [list(point) for point in points]})
    colours = []
    for index, item in enumerate(highlight):
        name, colour = (item.get("country"), item.get("color")) if isinstance(item, dict) else (item, None)
        country = find_country(name)
        colour = (colour or HIGHLIGHTS[index % len(HIGHLIGHTS)]).lower()
        if not re.fullmatch(r"#[0-9a-f]{6}", colour):
            raise ValueError(f"The colour of {country['name']} is a hex colour such as #3f8f5f.")
        if any(entry["code"] == country["code"] for entry in colours):
            continue
        colours.append({"code": country["code"], "name": country["name"], "color": colour})
    story = [(pin["lat"], pin["lon"]) for pin in resolved_pins] + [tuple(p) for r in resolved_routes
                                                                  for p in r["points"]]
    if frame_countries:
        if not isinstance(frame_countries, (list, tuple)):
            raise ValueError("frame_countries is a list of country names.")
        start = _countries_bbox(frame_countries, 0.08)
    elif isinstance(region, str) and region:
        if region not in REGIONS:
            raise ValueError(f"The region is one of {', '.join(REGIONS)}, or a box [west, south, east, north].")
        start = list(REGIONS[region])
    elif region:
        start = _bbox(region, "The region")
    elif story:
        start = _bbox_of(story, 0.6 if camera_to else 0.25, 4.0 if camera_to else 1.5)
    elif colours:
        start = _countries_bbox([c["code"] for c in colours], 0.15)
    else:
        start = list(REGIONS["world"])
    end = None
    if camera_to in ("route", "pins"):
        if not story:
            raise ValueError("The camera moves in to the route and pins; this map has none. Add a pin or a route, "
                             "or let the camera stay.")
        end = _bbox_of(story, 0.2)
    elif isinstance(camera_to, (list, tuple)) and camera_to:
        if all(isinstance(v, str) for v in camera_to):
            end = _countries_bbox(camera_to, 0.08)
        else:
            end = _bbox(camera_to, "The camera's end framing")
    elif camera_to not in ("", None, "none"):
        raise ValueError("camera_to is \"\" (the camera stays), \"route\" (move in to the route and pins), a box "
                         "[west, south, east, north] or a list of countries.")
    args = {"region": deepcopy(region), "frame_countries": list(frame_countries or []),
            "highlight": deepcopy(highlight),
            "pins": deepcopy(pins), "routes": deepcopy(routes), "camera_to": deepcopy(camera_to or ""),
            "route_kind": route_kind, "easing": easing, "language": language, "title": title.strip()[:120],
            "route_ms": route_ms, "camera_ms": camera_ms, "style": style}
    return {"start": [round(v, 4) for v in start], "end": [round(v, 4) for v in end] if end else None,
            "highlight": colours, "pins": resolved_pins, "routes": resolved_routes, "route_kind": route_kind,
            "easing": easing, "language": language, "title": title.strip()[:120], "route_ms": route_ms,
            "camera_ms": camera_ms, "style": style, "args": json.loads(json.dumps(args, ensure_ascii=False))}


# ----------------------------------------------------------------------------- geometry helpers
def _great_circle(a, b, step_deg: float = 1.5) -> list[tuple[float, float]]:
    """(lat, lon) points along the great circle from a to b (both ends included), about every ``step_deg``."""
    def vector(lat, lon):
        phi, lam = math.radians(lat), math.radians(lon)
        return math.cos(phi) * math.cos(lam), math.cos(phi) * math.sin(lam), math.sin(phi)
    va, vb = vector(*a), vector(*b)
    dot = max(-1.0, min(1.0, sum(x * y for x, y in zip(va, vb))))
    angle = math.acos(dot)
    if angle < 1e-9:
        return [tuple(a), tuple(b)]
    count = max(1, math.ceil(math.degrees(angle) / step_deg))
    points = []
    for index in range(count + 1):
        t = index / count
        wa, wb = math.sin((1 - t) * angle) / math.sin(angle), math.sin(t * angle) / math.sin(angle)
        x, y, z = (wa * p + wb * q for p, q in zip(va, vb))
        points.append((math.degrees(math.atan2(z, math.hypot(x, y))), math.degrees(math.atan2(y, x))))
    points[0], points[-1] = tuple(a), tuple(b)
    return points


def _resample(points: list, count: int) -> list:
    """At most ``count`` points along a polyline, evenly by length (the first and last kept)."""
    if len(points) <= count:
        return points
    lengths = [0.0]
    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        lengths.append(lengths[-1] + math.hypot(x1 - x0, y1 - y0))
    total = lengths[-1] or 1.0
    found, index = [], 0
    for step in range(count):
        target = total * step / (count - 1)
        while index < len(points) - 2 and lengths[index + 1] < target:
            index += 1
        span = (lengths[index + 1] - lengths[index]) or 1.0
        f = max(0.0, min(1.0, (target - lengths[index]) / span))
        (x0, y0), (x1, y1) = points[index], points[index + 1]
        found.append((x0 + (x1 - x0) * f, y0 + (y1 - y0) * f))
    return found


def _thin(points: list, least_px: float) -> list:
    kept = [points[0]]
    for point in points[1:]:
        if math.hypot(point[0] - kept[-1][0], point[1] - kept[-1][1]) >= least_px:
            kept.append(point)
    return kept


def uses_detail(bbox) -> bool:
    """Whether a map showing ``bbox`` [west, south, east, north] is drawn from the 1:50m file: its longitude span
    (times the cosine of its middle latitude) and its latitude span are both at most DETAIL_MAX_SPAN degrees."""
    west, south, east, north = bbox
    cos = max(0.2, math.cos(math.radians((south + north) / 2)))
    return max((east - west) * cos, north - south) <= DETAIL_MAX_SPAN


def clip_ring(points: list, left: float, top: float, right: float, bottom: float) -> list:
    """A closed ring of canvas points cut to the box (left, top, right, bottom) (Sutherland-Hodgman): what lies
    outside is replaced by the box's edge, so the ring stays closed and filled where it is seen. [] when nothing of
    it is inside."""
    def cut(ring, inside, cross):
        found = []
        for index, current in enumerate(ring):
            previous = ring[index - 1]
            if inside(current):
                if not inside(previous):
                    found.append(cross(previous, current))
                found.append(current)
            elif inside(previous):
                found.append(cross(previous, current))
        return found

    def at_x(x):
        return lambda a, b: (x, a[1] + (b[1] - a[1]) * (x - a[0]) / (b[0] - a[0]))

    def at_y(y):
        return lambda a, b: (a[0] + (b[0] - a[0]) * (y - a[1]) / (b[1] - a[1]), y)
    ring = [tuple(point) for point in points]
    if len(ring) > 1 and ring[0] == ring[-1]:
        ring = ring[:-1]
    for inside, cross in ((lambda p: p[0] >= left, at_x(left)), (lambda p: p[0] <= right, at_x(right)),
                          (lambda p: p[1] >= top, at_y(top)), (lambda p: p[1] <= bottom, at_y(bottom))):
        ring = cut(ring, inside, cross)
        if not ring:
            return []
    kept = [ring[0]]
    for point in ring[1:]:
        if point != kept[-1]:
            kept.append(point)
    return kept if len(kept) >= 3 else []


def _area(points: list) -> float:
    return abs(sum(x0 * y1 - x1 * y0 for (x0, y0), (x1, y1) in zip(points, points[1:] + points[:1]))) / 2


def _box_nodes(points: list) -> tuple[tuple[float, float, float, float], list]:
    """(x, y, width, height) of the points' box and the path nodes normalised to it (straight segments: the
    handles sit on the node)."""
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    x, y = min(xs), min(ys)
    width, height = max(1.0, max(xs) - x), max(1.0, max(ys) - y)
    nodes = []
    for px, py in points:
        nx, ny = round((px - x) / width, 4), round((py - y) / height, 4)
        nodes.append([nx, ny, nx, ny, nx, ny])
    return (round(x, 2), round(y, 2), round(width, 2), round(height, 2)), nodes


def _inverse_progress(fraction: float, curve) -> float:
    """The time share at which an eased move has covered ``fraction`` of its way (the curve stays in 0..1)."""
    from easing import progress
    if fraction <= 0:
        return 0.0
    if fraction >= 1:
        return 1.0
    low, high = 0.0, 1.0
    for _ in range(30):
        middle = (low + high) / 2
        if progress(middle, curve) < fraction:
            low = middle
        else:
            high = middle
    return (low + high) / 2


def draw_keys(points: list, duration_ms: int, curve) -> tuple[list, list[int]]:
    """The path keyframes of a route drawing itself over ``duration_ms``: node k arrives at the eased time its
    share of the length is reached; until then it waits on the front (so the drawn part ends exactly at the front).
    Returns (keyframes, the arrival time of every node)."""
    lengths = [0.0]
    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        lengths.append(lengths[-1] + math.hypot(x1 - x0, y1 - y0))
    total = lengths[-1] or 1.0
    times = []
    for index, length in enumerate(lengths):
        time = round(duration_ms * _inverse_progress(length / total, curve))
        if index == len(lengths) - 1:
            time = duration_ms
        if times:
            time = max(time, times[-1] + 1)
        times.append(time)
    _box, nodes = _box_nodes(points)
    keys = [[time, [deepcopy(nodes[min(j, k)]) for j in range(len(nodes))]] for k, time in enumerate(times)]
    return keys, times


# ----------------------------------------------------------------------------- the template
def _fit(aspect: str, size) -> tuple[float, float, float, float, float]:
    """How the instance will be fitted to the sequence: (scale, dx, dy, width, height) - what an anchor needs."""
    width, height = canvas(aspect)
    if not size:
        return 1.0, 0.0, 0.0, float(width), float(height)
    target_w, target_h = (float(v) for v in size)
    scale = min(target_w / width, target_h / height)
    return scale, (target_w - width * scale) / 2, (target_h - height * scale) / 2, target_w, target_h


def _anchor(fit, x: float, y: float) -> tuple[float, float]:
    scale, dx, dy, width, height = fit
    return (round(max(0.0, min(1.0, (x * scale + dx) / width)), 5),
            round(max(0.0, min(1.0, (y * scale + dy) / height)), 5))


def _view(projection: Projection, bbox, width: float, height: float) -> tuple[float, float, float]:
    """(centre x, centre y, width) on the canvas of the framing of ``bbox``: grown to the canvas's shape, no
    smaller than 1 / MAX_ZOOM of the canvas, kept inside it."""
    x0, y0, x1, y1 = projection.rect(bbox)
    view_w = max(x1 - x0, (y1 - y0) * width / height, width / MAX_ZOOM)
    view_w = min(view_w, width)
    view_h = view_w * height / width
    cx = max(view_w / 2, min(width - view_w / 2, (x0 + x1) / 2))
    cy = max(view_h / 2, min(height - view_h / 2, (y0 + y1) / 2))
    return cx, cy, view_w


def _transform(ident: str, keys: dict | None = None, params: dict | None = None) -> Effect:
    values = deepcopy(EFFECT_SPECS["transform"]["defaults"])
    values.update(params or {})
    return Effect(ident, "transform", params=values, keyframes=keys or {})


def _eased_keys(curve, start_ms: int, end_ms: int, a: float, b: float) -> list[Keyframe]:
    return [Keyframe(int(start_ms), float(a), "cubic", list(curve)),
            Keyframe(int(end_ms), float(b), "cubic", list(curve))]


def map_template(spec: dict, *, aspect: str = "16:9", size=None) -> dict:
    """A valid template of the map ``spec`` (map_spec) authored for ``aspect`` (and fitted for a sequence of
    ``size`` (width, height) when its shape is not exactly the aspect's): the sea, the countries in a "Map" group
    whose Transform keys are the camera, the routes drawing themselves, the pins popping in with their labels.
    The labels, the title, the colours, the font and the length are its parameters; the data is its generator
    record."""
    import easing as easing_module
    from easing import overshoots, preset_curve
    width, height = canvas(aspect)
    base = min(width, height)
    fit = _fit(aspect, size)
    centre = (width / 2, height / 2)
    start_box, end_box = spec["start"], spec["end"]
    union = list(start_box)
    if end_box:
        union = [min(start_box[0], end_box[0]), min(start_box[1], end_box[1]), max(start_box[2], end_box[2]),
                 max(start_box[3], end_box[3])]
    projection = Projection(union, width, height)
    start_view = _view(projection, start_box, width, height)
    end_view = _view(projection, end_box, width, height) if end_box else start_view
    zoom_start, zoom_end = width / start_view[2], width / end_view[2]
    moves = end_box is not None and (abs(zoom_start - zoom_end) > 1e-3 or abs(start_view[0] - end_view[0]) > 0.5
                                     or abs(start_view[1] - end_view[1]) > 0.5)
    camera_curve = preset_curve(spec["easing"])
    route_curve = camera_curve if not overshoots(camera_curve) else easing_module.PRESETS["Ease In / Out"]
    camera_end = CAMERA_DELAY_MS + spec["camera_ms"] if moves else 0
    story_start = camera_end + 200 if moves else 500

    def screen(x, y):
        """A canvas pixel of the drawn map as the settled camera shows it (routes, pins and labels live here)."""
        return (zoom_end * (x - end_view[0]) + centre[0], zoom_end * (y - end_view[1]) + centre[1])

    # --- the timing first (the template's length depends on it): the routes' screen points and node arrivals.
    route_plans, clock, min_needed = [], story_start, story_start
    for route in spec["routes"]:
        stops = [tuple(point) for point in route["points"]]
        geo = []
        for a, b in zip(stops, stops[1:]):
            leg = _great_circle(a, b) if spec["route_kind"] == "great_circle" else [a, b]
            geo.extend(leg if not geo else leg[1:])
        points = _resample(_densify([screen(*p) for p in projection.trace(geo)], 24), MAX_ROUTE_NODES)
        draw, times = draw_keys(points, spec["route_ms"], route_curve)
        route_plans.append((points, draw, times, clock))
        clock += times[-1]
        min_needed = max(min_needed, clock)
        clock += ROUTE_GAP_MS
    radius = 0.012 * base
    tolerance = 0.03 * base
    pin_plans, loose = [], 0
    for pin in spec["pins"]:
        px, py = screen(*projection.pixel(pin["lat"], pin["lon"]))
        arrival, nearest = None, tolerance
        for points, _draw, times, begin in route_plans:  # The route node nearest the pin (the first route wins).
            for (nx, ny), t in zip(points, times):
                distance = math.hypot(nx - px, ny - py)
                if distance < nearest - 0.01:
                    arrival, nearest = begin + t, distance
        if arrival is None:
            arrival = story_start + loose * PIN_STAGGER_MS
            loose += 1
        pin_plans.append((px, py, int(arrival)))
        min_needed = max(min_needed, int(arrival) + POP_MS)
    least = min_needed + HOLD_MS
    if least > MAX_DURATION_MS:
        raise ValueError("This map's animation would be too long; use fewer routes or shorter drawing times.")
    length = max(DEFAULT_DURATION_MS, least)

    # --- the countries in view (rings as paths), the highlighted ones last so their borders sit on top.
    highlight = {entry["code"]: index for index, entry in enumerate(spec["highlight"])}
    rings = []
    # A small region is drawn from the sharper 1:50m file, each ring cut to the picture (question 142).
    detail = uses_detail(union)
    countries = load_countries(DETAIL_FILE, DETAIL_SHA256) if detail else load_countries()
    reach = 0.52 * height / projection.k  # Degrees of latitude from the middle to just past the picture's edge.
    for country in countries:
        for ring, (low, high) in zip(country["rings"], country["ring_lats"]):
            if detail and (high < projection.lat_c - reach or low > projection.lat_c + reach):
                continue  # Wholly above or below the picture (latitude never wraps): not traced at all.
            points = projection.trace([(lat, lon) for lon, lat in ring])
            xs, ys = [p[0] for p in points], [p[1] for p in points]
            if max(xs) < -0.02 * width or min(xs) > 1.02 * width or max(ys) < -0.02 * height or min(ys) > 1.02 * height:
                continue
            if detail:
                points = clip_ring(points, -0.02 * width, -0.02 * height, 1.02 * width, 1.02 * height)
                if not points:
                    continue
            area = _area(points)
            if area < 4.0 and country["code"] not in highlight:
                continue
            points = _thin(points[:-1] if points[0] == points[-1] else points, 1.2)
            if len(points) < 3:
                continue
            if len(points) > 256:
                points = _resample(points, 256)
            rings.append((country["code"] in highlight, -area, country["code"], points))
    plain = sorted((r for r in rings if not r[0]), key=lambda r: r[1])
    marked = [r for r in rings if r[0]]
    plain = plain[:max(0, MAX_SHAPES - len(marked))]
    kept = []
    for code in highlight:  # A highlight colour changes at most MAX_TARGETS shapes: the largest of that country.
        kept += sorted((r for r in marked if r[2] == code), key=lambda r: r[1])[:MAX_TARGETS]
    marked = kept
    shapes = sorted(plain, key=lambda r: r[2]) + sorted(marked, key=lambda r: (highlight[r[2]], r[1]))

    builder = Builder("Map", aspect, length)
    sea, land, border_colour = STYLES[spec.get("style", "dark")]
    builder.layer("Sea", Graphic(kind="rectangle", text="", x=0, y=0, width=width, height=height, color=sea))
    border = round(max(0.3, 0.0016 * base / math.sqrt(zoom_start * zoom_end)), 2)
    highlight_layers = {code: [] for code in highlight}
    for number, (marked_ring, _area_neg, code, points) in enumerate(shapes, 1):
        (x, y, w, h), nodes = _box_nodes(points)
        colour = spec["highlight"][highlight[code]]["color"] if marked_ring else land
        name = f"{code} {number}"
        builder.layer(name, Graphic(kind="path", text="", x=x, y=y, width=w, height=h, color=colour,
                                    stroke_color=border_colour, stroke_width=border, path_points=nodes,
                                    path_closed=True),
                      track=name)
        if marked_ring:
            highlight_layers[code].append(name)
    country_clips = [clip for clip in builder.project.clips if clip.id != builder.project.clips[0].id]

    # --- the camera: one layer group around the countries, its Transform keyed from the start to the end framing.
    keys = {}
    params = {}
    if moves:
        t0, t1 = CAMERA_DELAY_MS, camera_end
        a0, a1 = _anchor(fit, start_view[0], start_view[1]), _anchor(fit, end_view[0], end_view[1])
        keys = {"anchor_x": _eased_keys(camera_curve, t0, t1, a0[0], a1[0]),
                "anchor_y": _eased_keys(camera_curve, t0, t1, a0[1], a1[1]),
                "x": _eased_keys(camera_curve, t0, t1, round(centre[0] - start_view[0], 3),
                                 round(centre[0] - end_view[0], 3)),
                "y": _eased_keys(camera_curve, t0, t1, round(centre[1] - start_view[1], 3),
                                 round(centre[1] - end_view[1], 3)),
                "scale": _eased_keys(camera_curve, t0, t1, round(zoom_start, 5), round(zoom_end, 5))}
    else:
        anchor = _anchor(fit, end_view[0], end_view[1])
        params = {"anchor_x": anchor[0], "anchor_y": anchor[1], "x": round(centre[0] - end_view[0], 3),
                  "y": round(centre[1] - end_view[1], 3), "scale": round(zoom_end, 5)}
    project = builder.project
    project.sources.append(Source("map-group", "", "Map", "Graphic", MAX_TIME_MS, True, False, width, height,
                                  graphic=Graphic(kind="null", text="", x=0, y=0, width=1, height=1)))
    project.tracks.insert(1, Track("t-map", "Map", "Video"))
    project.clips.append(Clip("c-map", "map-group", "t-map", 0, 0, builder.duration_ms,
                              [_transform("e-camera", keys, params)], is_group=True))
    for clip in country_clips:
        clip.parent_id = "c-map"

    # --- the routes, drawing themselves in screen space after the camera has settled.
    texts, route_layers = [], []
    stroke = round(0.008 * base, 2)
    for number, (points, draw, times, begin) in enumerate(route_plans, 1):
        (x, y, w, h), nodes = _box_nodes(points)

        def route_graphic(keys=None, x=x, y=y, w=w, h=h, nodes=nodes):
            return Graphic(kind="path", text="", x=x, y=y, width=w, height=h, color=ROUTE, stroke_color=ROUTE,
                           stroke_width=stroke, fill_enabled=False, path_closed=False, path_points=deepcopy(nodes),
                           path_keyframes=keys or [])
        end = begin + times[-1]
        builder.layer(f"Route {number} draw", route_graphic(draw), start_ms=begin, end_ms=end, track=f"Route {number}")
        builder.layer(f"Route {number}", route_graphic(), start_ms=end, track=f"Route {number}")
        route_layers += [f"Route {number} draw", f"Route {number}"]

    # --- the pins: each pops in when a route reaches it (or one after another), its label fading in with it.
    font_size = round(0.04 * base, 1)
    urdu = spec["language"] == "ur"
    family, line = (URDU_FONT, NASTALIQ_LINE) if urdu else (FONT, LINE)
    pin_layers, parameters, taken = [], [], []
    for number, (pin, (px, py, arrival)) in enumerate(zip(spec["pins"], pin_plans), 1):
        box = (round(px - radius, 2), round(py - radius, 2), round(radius * 2, 2), round(radius * 2, 2))
        dot_stroke = round(0.003 * base, 2)
        pop = Graphic(kind="path", text="", x=box[0], y=box[1], width=box[2], height=box[3], color=PIN,
                      stroke_color=TEXT, stroke_width=dot_stroke, path_closed=True, path_points=_circle_nodes(1.0),
                      path_keyframes=pop_keys())
        builder.layer(f"Pin {number} pop", pop, start_ms=arrival, end_ms=arrival + POP_MS, track=f"Pin {number}")
        dot = Graphic(kind="ellipse", text="", x=box[0], y=box[1], width=box[2], height=box[3], color=PIN,
                      stroke_color=TEXT, stroke_width=dot_stroke)
        builder.layer(f"Pin {number}", dot, start_ms=arrival + POP_MS, track=f"Pin {number}")
        pin_layers += [f"Pin {number} pop", f"Pin {number}"]
        (label_x, label_y, box_w, box_h), alignment = label_place(pin["label"], px, py, radius, font_size, width,
                                                                   height, taken, line=line)
        taken.append((label_x, label_y, box_w, box_h))
        label = Graphic(kind="text", text=pin["label"], x=round(label_x, 2), y=round(label_y, 2), width=round(box_w, 2),
                        height=round(box_h, 2), color=TEXT, font_family=family, font_size=font_size, bold=True,
                        alignment=alignment, stroke_color=OUTLINE, stroke_width=round(font_size * 0.08, 2))
        builder.layer(f"Label {number}", label, start_ms=min(arrival + 100, builder.duration_ms - 1),
                      fade_in_ms=LABEL_FADE_MS)
        texts.append(f"Label {number}")
        parameters.append(text_param(f"pin_{number}", f"Pin {number} label", pin["label"],
                                     [(f"Label {number}", "text")], max_length=MAX_LABEL))
    if spec["title"]:
        builder.layer("Title", Graphic(kind="text", text=spec["title"], x=round(0.05 * width, 1),
                                       y=round(0.04 * height, 1), width=round(0.9 * width, 1),
                                       height=round(0.09 * base * line / LINE, 1), color=TEXT, font_family=family,
                                       font_size=round(0.055 * base, 1), bold=True, alignment="left",
                                       stroke_color=OUTLINE, stroke_width=round(0.004 * base, 2)),
                      start_ms=0, fade_in_ms=400)
        texts.append("Title")
        parameters.insert(0, text_param("title", "Title", spec["title"], [("Title", "text")], max_length=120))
    # --- the parameters: colours (Brand Kit roles), the label words, the font and the length.
    parameters.append(color_param("sea", "Sea colour", sea, [("Sea", "color")], role="background"))
    for index, entry in enumerate(spec["highlight"], 1):
        names = highlight_layers.get(entry["code"]) or []
        if names:
            parameters.append(color_param(f"highlight_{index}", f"{entry['name']} colour", entry["color"],
                                          [(name, "color") for name in names], role="primary" if index == 1 else None))
    if route_layers:
        parameters.append(color_param("route", "Route colour", ROUTE,
                                      [(name, prop) for name in route_layers for prop in ("color", "stroke_color")],
                                      role="accent"))
    if pin_layers:
        parameters.append(color_param("pins", "Pin colour", PIN, [(name, "color") for name in pin_layers]))
    if texts:
        parameters.append(color_param("text_color", "Label colour", TEXT, [(name, "color") for name in texts],
                                      role="text"))
        font = font_param(texts)
        if urdu:  # Noto Nastaliq Urdu stays: the Brand Kit's heading font is a Latin one for most channels.
            font["default"] = URDU_FONT
            font.pop("brand_role", None)
        parameters.append(font)
    parameters.append(duration_param(length, least))
    places = [pin["label"] for pin in spec["pins"]][:3]
    name = "Map" + (f" - {spec['title']}" if spec["title"] else (f" - {', '.join(places)}" if places else ""))
    use_when = ("A documentary map made by Picture and Motion > Map...: countries, routes that draw themselves, "
                "pins with labels and a camera move. Its labels, title, colours, font and length are its values; "
                "other places or routes need the Map dialog.")
    record = {"kind": "map", "args": spec["args"], "min_duration_ms": least, "zoom": [round(zoom_start, 4),
                                                                                    round(zoom_end, 4)],
              "projection": {"kind": "equirectangular", "standard_parallel": round(projection.lat_c, 4),
                             "centre_lon": round(projection.lon_c, 4), "px_per_degree": round(projection.k, 4)},
              "data": "Natural Earth 1:50m" if detail else "Natural Earth 1:110m"}
    letterboxed = size is not None and (fit[1] > 0.5 or fit[2] > 0.5)
    template_id = digest_id("map", spec["args"], aspect, list(size) if letterboxed else None)
    return finish(template_id, name[:80], use_when, ["map", "documentary", "generated", "journey"], aspect, builder,
                  parameters, record)


_KAPPA = 0.5523  # Bezier handle length of a quarter circle (radius 1).


def _circle_nodes(scale: float) -> list:
    """Path nodes of a circle filling its box, shrunk to ``scale`` around the box's centre (four nodes with the
    handles of quarter-circle arcs)."""
    nodes = []
    for angle in (0, 90, 180, 270):
        a = math.radians(angle)
        cx, cy = math.cos(a), math.sin(a)
        tx, ty = -math.sin(a), math.cos(a)  # The direction the circle runs (clockwise on screen).
        point = [cx, cy, cx - _KAPPA * tx, cy - _KAPPA * ty, cx + _KAPPA * tx, cy + _KAPPA * ty]
        nodes.append([round(0.5 + 0.5 * scale * v, 5) for v in point])
    return nodes


def pop_keys(steps: int = 8) -> list:
    """Path keyframes of a pin popping in over POP_MS: the circle grows from nothing with the "Back-out" preset
    (a little past its size, then back), sampled at ``steps`` keys (the path moves straight between keys)."""
    from easing import preset_curve, progress
    curve = preset_curve("Back-out")
    return [[round(POP_MS * step / steps), _circle_nodes(max(0.001, progress(step / steps, curve)))]
            for step in range(steps + 1)]


def text_width(text: str, font_size: float) -> float:
    """A generous estimate of a label's drawn width (bold Latin and Arabic script run about 0.6 em a letter)."""
    return max(font_size, 0.62 * font_size * len(text)) + font_size * 0.6


def label_place(text: str, px: float, py: float, radius: float, font_size: float, width: float, height: float,
                taken: list, line: float = LINE) -> tuple[tuple[float, float, float, float], str]:
    """Where a pin's label goes: ((x, y, width, height), alignment) - above the pin, else below, right or left of
    it, whichever overlaps no label placed before (``taken``) and stays on the picture; above when none is free.
    The box is ``line`` font sizes high (NASTALIQ_LINE for Urdu)."""
    box_w = min(0.45 * width, text_width(text, font_size))
    box_h = font_size * line
    gap = radius * 1.5
    candidates = [((px - box_w / 2, py - gap - box_h), "center"), ((px - box_w / 2, py + gap), "center"),
                  ((px + gap, py - box_h / 2), "left"), ((px - gap - box_w, py - box_h / 2), "right")]
    on_picture = 0 <= px <= width and 0 <= py <= height

    def clamp(x, y):
        if not on_picture:
            return x, y
        return max(0.01 * width, min(0.99 * width - box_w, x)), max(0.01 * height, min(0.99 * height - box_h, y))

    def free(x, y):
        inside = 0.01 * height <= y <= 0.99 * height - box_h or not on_picture
        return inside and all(x + box_w <= ox or ox + ow <= x or y + box_h <= oy or oy + oh <= y
                              for ox, oy, ow, oh in taken)
    for (x, y), alignment in candidates:
        if free(*clamp(x, y)) and (not on_picture or 0 <= x and x + box_w <= width or alignment == "center"):
            x, y = clamp(x, y)
            return (x, y, box_w, box_h), alignment
    x, y = clamp(*candidates[0][0])
    return (x, y, box_w, box_h), "center"


def _densify(points: list, count: int) -> list:
    """A straight polyline with extra points along each segment (so a drawn straight route has enough nodes for
    its front to move smoothly)."""
    found = [points[0]]
    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        for step in range(1, count + 1):
            f = step / count
            found.append((x0 + (x1 - x0) * f, y0 + (y1 - y0) * f))
    return found


def map_data(generator: dict) -> dict:
    """What the Map dialog shows for a placed map: the arguments it was made with, the labels and title as the
    owner edited them in Picture and Motion > Template, and its length."""
    args = deepcopy(generator.get("args") or {})
    values = generator.get("instance_values") or {}
    pins = list(args.get("pins") or [])
    for index, pin in enumerate(pins):
        edited = values.get(f"pin_{index + 1}")
        if isinstance(edited, str) and edited.strip():
            if isinstance(pin, str):
                found = place(pin)
                default = found[args.get("language", DEFAULT_LANGUAGE)] if found else pin
                if edited != default:
                    pins[index] = {"place": pin, "label": edited}
            elif isinstance(pin, dict):
                pins[index] = {**pin, "label": edited}
    args["pins"] = pins
    if isinstance(values.get("title"), str):
        args["title"] = values["title"]
    args["duration_ms"] = int(values.get("length", DEFAULT_DURATION_MS))
    return args


# ----------------------------------------------------------------------------- the command
def insert_map(self, region: object = None, frame_countries: list | None = None, highlight: list | None = None,
               pins: list | None = None, routes: list | None = None, camera_to: object = "",
               route_kind: str = "great_circle", easing: str = "Move", language: str = DEFAULT_LANGUAGE,
               title: str = "", duration_ms: int = DEFAULT_DURATION_MS, route_ms: int = ROUTE_MS, camera_ms: int = CAMERA_MS,
               style: str = "dark", start_ms: int | None = None, track_id: str | None = None,
               replace_clip_id: str | None = None) -> str:
    """An animated documentary map as a template instance on a new track (or ``track_id``) at ``start_ms`` for
    ``duration_ms``, made for the sequence's shape: the region (a preset of REGIONS, a box [west, south, east,
    north] or the countries ``frame_countries``), the ``highlight`` countries in their colours, ``pins`` (place
    names or {"lat", "lon", "label"}; labels in ``language``), ``routes`` (lists of stops) drawing themselves along
    the great circle or straight, and the camera moving in (``camera_to`` "route", a box or countries) with the
    ``easing`` preset; ``style`` "dark" or "light" sets the sea, land and borders. ``replace_clip_id``: that map
    goes and this one takes its place. One undo. Returns the clip
    id; the labels, title and colours are editable in Picture and Motion > Template."""
    aspect = aspect_of(self.project.width, self.project.height)
    spec = map_spec(region, frame_countries, highlight, pins, routes, camera_to, route_kind, easing, language, title,
                    route_ms, camera_ms, style)
    template = map_template(spec, aspect=aspect, size=(self.project.width, self.project.height))
    least = template["generator"]["min_duration_ms"]
    if not isinstance(duration_ms, int) or isinstance(duration_ms, bool) or not least <= duration_ms <= MAX_DURATION_MS:
        raise ValueError(f"This map needs at least {least} ms for its animation (whole milliseconds, up to "
                         f"{MAX_DURATION_MS}).")
    values = {"length": duration_ms}
    if spec["title"]:
        values["title"] = spec["title"]
    return insert_generated(self, template, values, start_ms, track_id, replace_clip_id)


METHODS = {"insert_map": insert_map}


def attach(editor_class) -> None:
    """Give the Editor the map.insert command method (command_catalog registers it)."""
    for name, function in METHODS.items():
        if getattr(editor_class, name, None) is None:
            setattr(editor_class, name, function)


__all__ = ["DATA_FILE", "DATA_SHA256", "DATA_TAG", "DATA_URL", "DETAIL_FILE", "DETAIL_MAX_SPAN", "DETAIL_SHA256",
           "DETAIL_URL", "LANGUAGES", "MAX_PINS", "MAX_ZOOM", "PICTURE_RULE", "PLACES", "Projection", "REGIONS",
           "ROUTE_KINDS", "attach", "clip_ring", "draw_keys", "file_digest", "find_country", "insert_map",
           "load_countries", "map_data", "map_spec", "map_template", "parse_pin_line", "parse_route_line", "place",
           "resolve_pin", "resolve_stop", "uses_detail"]
