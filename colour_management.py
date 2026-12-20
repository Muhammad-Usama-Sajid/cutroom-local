"""Colour management: each source's input colour space, the Rec.709 working space and baked 3D LUTs (OpenColorIO).

Plan v2 Phase C (C20), research report 05 section 2.6 (docs/research/colour-management.md has the measurements).

- Input colour space per source. Detected from the probe (Source.color_transfer / color_primaries / color_space):
  PQ and HLG are HDR, a BT.2020 picture is wide-gamut SDR, sRGB and everything else is Rec.709. Camera log files
  carry no tag FFmpeg can read, so S-Log3, V-Log, LogC, Apple Log, D-Log and Canon Log are chosen by hand in the
  Media Bin (the Colour button; Source.color_input, schema 20; "" = detected; command source.color_input).
- The working space is Rec.709 SDR (BT.1886 display), the owner's delivery. The display transform (the Monitor)
  and the output transform (every export) are the same: Rec.709 SDR, tagged bt709 by the encoder.
- HDR "natural" (the default for PQ / HLG) is the chain the editor has used since 5 Nov
  (media_engine.hdr_tone_map_filters: zscale + tonemap mobius), with or without OpenColorIO. It was measured against
  an OpenColorIO version of the same curve (14 Nov, 60 frames, 1080p): mean error to the SDR original PQ 10.5 / HLG
  8.5 for the zscale chain, 17.0 / 40.2 for the 33-point LUT, and the LUT was not faster. So it stays.
- Every other source that is not Rec.709 gets ONE transform from its input space to the working space. OpenColorIO
  evaluates it once, on a 33-point grid, and it is written as a .cube 3D LUT under <data>/cache/luts (named by the
  transform's description and the OpenColorIO version, so a new version bakes again). FFmpeg's lut3d applies it in
  the shared graph, so the paused frame, live playback, cached ranges and the export use the same pixels. Used for:
  camera logs (the ACES 2.0 SDR output transform: they are scene-referred), Rec.2020 SDR (a gamut conversion) and
  the optional "ACES 2.0 film look" for PQ / HLG (inverse ACES 2.0 HDR 1000-nit output, then the SDR one).
- Without OpenColorIO (it is optional) the film looks fall back to the natural chain and the other spaces are shown
  as they are, with a warning in the Media Bin.

Security: OpenColorIO only WRITES these LUTs here (it never parses a user's file); FFmpeg reads them.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import tempfile
import threading

CUBE_SIZE = 33
RECIPE = 1  # Bump when a transform below changes: every cached LUT is baked again.
ACES_CONFIG = "studio-config-v4.0.0_aces-v2.0_ocio-v2.5"  # ACES 2.0, pinned so a newer OCIO keeps the same look.
SDR_DISPLAY, SDR_VIEW = "Rec.1886 Rec.709 - Display", "ACES 2.0 - SDR 100 nits (Rec.709)"
WORKING_SPACE = "rec709"
WORKING_SPACE_NAME = "Rec.709 SDR (BT.1886 display, 100 nits)"
OUTPUT_TRANSFORM_NAME = "Rec.709 SDR, the same as the Monitor (exports are tagged bt709)"
DETECT_NAME = "Detect from the file"

# key: (name shown to the owner, OCIO colour space for camera logs or "", YCbCr matrix when the file has no tag)
INPUT_SPACES = {
    "rec709": ("Rec.709 (normal video)", "", "bt709"),
    "srgb": ("sRGB (pictures)", "", "bt709"),
    "rec2020": ("Rec.2020 SDR (wide colour)", "", "bt2020"),
    "pq": ("HDR PQ (Rec.2100), natural look", "", "bt2020"),
    "hlg": ("HDR HLG (Rec.2100), natural look", "", "bt2020"),
    "pq_aces": ("HDR PQ (Rec.2100), ACES 2.0 film look", "", "bt2020"),
    "hlg_aces": ("HDR HLG (Rec.2100), ACES 2.0 film look", "", "bt2020"),
    "slog3": ("Sony S-Log3 / S-Gamut3.Cine", "S-Log3 S-Gamut3.Cine", "bt709"),
    "slog3_sgamut3": ("Sony S-Log3 / S-Gamut3", "S-Log3 S-Gamut3", "bt709"),
    "vlog": ("Panasonic V-Log / V-Gamut", "V-Log V-Gamut", "bt709"),
    "logc3": ("ARRI LogC3 (EI 800)", "ARRI LogC3 (EI800)", "bt709"),
    "logc4": ("ARRI LogC4", "ARRI LogC4", "bt709"),
    "applelog": ("Apple Log (iPhone)", "Apple Log", "bt2020"),
    "dlog": ("DJI D-Log / D-Gamut", "D-Log D-Gamut", "bt709"),
    "clog3": ("Canon Log 3 / Cinema Gamut", "CanonLog3 CinemaGamut D55", "bt709"),
}
COLOR_INPUTS = ("",) + tuple(INPUT_SPACES)  # Source.color_input: "" = detected from the file.
UNCHANGED = ("rec709", "srgb")  # Shown as they are (sRGB and Rec.709 share primaries; the editor treats both as video).
NATURAL_HDR = ("pq", "hlg")  # Today's zscale + tonemap chain (media_engine.hdr_tone_map_filters), never a LUT.
HDR_SPACES = ("pq", "hlg", "pq_aces", "hlg_aces")
LUT_SPACES = tuple(key for key in INPUT_SPACES if key not in UNCHANGED + NATURAL_HDR)
_TRANSFER = {"pq": "smpte2084", "hlg": "arib-std-b67", "pq_aces": "smpte2084", "hlg_aces": "arib-std-b67"}
_NATURAL = {"pq": "pq", "hlg": "hlg", "pq_aces": "pq", "hlg_aces": "hlg"}
_MATRICES = {"bt2020nc": "bt2020", "bt2020c": "bt2020", "bt709": "bt709", "smpte170m": "smpte170m",
             "bt470bg": "bt470bg"}
_HDR_VIEWS = {"pq_aces": ("Rec.2100-PQ - Display", "ACES 2.0 - HDR 1000 nits (Rec.2020)"),
              "hlg_aces": ("Rec.2100-HLG - Display", "ACES 2.0 - HDR 1000 nits (P3 D65)")}

# Where baked LUTs live. None: <the window's cache>/luts (next to media_engine.RASTER_CACHE_DIR, which the window
# sets to <data>/cache/rasters), else a folder in the system's temporary folder (tests, scripts).
CACHE_DIR: Path | None = None
_LOCK = threading.Lock()
_BAKED: dict[tuple, Path] = {}
STATS = {"baked": 0, "reused": 0}
_UNKNOWN = object()
_VERSION: object = _UNKNOWN


# ----------------------------------------------------------------------------- detection
def detect(source) -> str:
    """The input colour space the probe's tags say (a key of INPUT_SPACES)."""
    if getattr(source, "media_type", "") == "Graphic":
        return "rec709"
    transfer = getattr(source, "color_transfer", "") or ""
    primaries = getattr(source, "color_primaries", "") or ""
    if transfer == "smpte2084":
        return "pq"
    if transfer == "arib-std-b67":
        return "hlg"
    if transfer in ("bt2020-10", "bt2020-12") or primaries == "bt2020":
        return "rec2020"
    if transfer == "iec61966-2-1":
        return "srgb"
    return "rec709"


def input_space(source) -> str:
    """The space the source is read in: the owner's choice in the Media Bin, else the detected one."""
    if getattr(source, "media_type", "") == "Graphic":
        return "rec709"
    chosen = getattr(source, "color_input", "") or ""
    return chosen if chosen in INPUT_SPACES else detect(source)


def needs_transform(source) -> bool:
    return input_space(source) not in UNCHANGED


def name(key: str) -> str:
    """The name the owner sees for a value of Source.color_input ("" = detect)."""
    return DETECT_NAME if not key else INPUT_SPACES[key][0]


def describe(source) -> str:
    """One plain sentence for the Media Bin."""
    key = input_space(source)
    how = "chosen by you" if getattr(source, "color_input", "") else "found in the file"
    if key in UNCHANGED:
        return f"Colour: {name(key)} ({how}). Shown as it is."
    return f"Colour: {name(key)} ({how}). Changed to Rec.709 for the Monitor and the export."


def warning(source) -> str:
    """A Media Bin warning when the chosen space cannot be honoured (OpenColorIO missing), else ""."""
    key = input_space(source)
    if key not in LUT_SPACES or ocio_version() is not None:
        return ""
    if key in HDR_SPACES:
        return "OpenColorIO is not installed, so the film look is not used. The natural look is shown."
    return f"OpenColorIO is not installed, so {name(key)} is shown without a change. The colours look flat."


# ----------------------------------------------------------------------------- OpenColorIO
def ocio_version() -> str | None:
    """The installed OpenColorIO version, or None when it is not installed (it is optional)."""
    global _VERSION
    if _VERSION is _UNKNOWN:
        try:
            import PyOpenColorIO as ocio
        except ImportError:
            _VERSION = None
        else:
            _VERSION = str(ocio.__version__)
    return _VERSION  # type: ignore[return-value]


def recipe(key: str) -> str:
    """The transform's description: the cache name (with the OCIO version and the grid size) and the docs."""
    if key in _HDR_VIEWS:
        display, view = _HDR_VIEWS[key]
        return (f"{key}: inverse {display} / {view} to ACES2065-1, then {SDR_DISPLAY} / {SDR_VIEW}; "
                f"config {ACES_CONFIG}; recipe {RECIPE}")
    if key == "rec2020":
        return (f"rec2020: BT.1886 decode (Exponent 2.4), Linear Rec.2020 -> Linear Rec.709 (sRGB), clip 0..1, "
                f"BT.1886 encode; config {ACES_CONFIG}; recipe {RECIPE}")
    if key not in LUT_SPACES:
        raise ValueError(f"{key} has no LUT.")
    return f"{key}: {INPUT_SPACES[key][1]} -> {SDR_DISPLAY} / {SDR_VIEW}; config {ACES_CONFIG}; recipe {RECIPE}"


def _processors(key: str):
    """[OCIO CPU processor or "clip", ...]: R'G'B' code values (0..1) to Rec.709 code values (0..1)."""
    import PyOpenColorIO as ocio
    config = ocio.Config.CreateFromBuiltinConfig(ACES_CONFIG)

    def cpu(transform):
        return config.getProcessor(transform).getDefaultCPUProcessor()

    if key in _HDR_VIEWS:
        display, view = _HDR_VIEWS[key]
        return [cpu(ocio.GroupTransform([
            ocio.DisplayViewTransform("ACES2065-1", display, view, direction=ocio.TRANSFORM_DIR_INVERSE),
            ocio.DisplayViewTransform("ACES2065-1", SDR_DISPLAY, SDR_VIEW)])), "clip"]
    if key == "rec2020":
        # BT.1886: the display gamma 2.4 that zimg (zscale t=709) and the ACES Rec.709 display use (measured 14 Nov).
        gamma = [2.4, 2.4, 2.4, 1.0]
        encode = ocio.ExponentTransform(gamma, direction=ocio.TRANSFORM_DIR_INVERSE)
        to_709 = ocio.ColorSpaceTransform("Linear Rec.2020", "Linear Rec.709 (sRGB)")
        return [cpu(ocio.GroupTransform([ocio.ExponentTransform(gamma), to_709])), "clip", cpu(encode)]
    return [cpu(ocio.DisplayViewTransform(INPUT_SPACES[key][1], SDR_DISPLAY, SDR_VIEW)), "clip"]


def lut_values(key: str, size: int = CUBE_SIZE):
    """The (size**3, 3) float32 table, red fastest (the .cube order), evaluated by OpenColorIO."""
    import numpy as np
    steps = np.arange(size, dtype=np.float32) / np.float32(size - 1)
    blue, green, red = np.meshgrid(steps, steps, steps, indexing="ij")
    values = np.ascontiguousarray(np.stack([red.ravel(), green.ravel(), blue.ravel()], axis=1), dtype=np.float32)
    for step in _processors(key):
        if isinstance(step, str):
            values = np.clip(values, 0.0, 1.0)
        else:
            values = np.ascontiguousarray(values, dtype=np.float32)
            step.applyRGB(values)
    return np.clip(np.nan_to_num(values, nan=0.0), 0.0, 1.0)


def cube_text(key: str, size: int = CUBE_SIZE) -> str:
    values = lut_values(key, size)
    lines = [f"# Cutroom Local colour management: {recipe(key)}", f"# OpenColorIO {ocio_version()}",
             f'TITLE "Cutroom {key}"', f"LUT_3D_SIZE {size}"]
    lines += [f"{r:.6f} {g:.6f} {b:.6f}" for r, g, b in values.tolist()]
    return "\n".join(lines) + "\n"


def cache_dir() -> Path:
    if CACHE_DIR is not None:
        return Path(CACHE_DIR)
    import media_engine
    if media_engine.RASTER_CACHE_DIR is not None:
        return Path(media_engine.RASTER_CACHE_DIR).parent / "luts"
    return Path(tempfile.gettempdir()) / "cutroom-local-luts"


def lut_path(key: str, size: int = CUBE_SIZE) -> Path | None:
    """The baked .cube for this input space (baked once, then reused), or None without OpenColorIO / for a space
    that needs no LUT."""
    if key not in LUT_SPACES:
        return None
    version = ocio_version()
    if version is None:
        return None
    folder = cache_dir()
    digest = hashlib.sha256(f"{recipe(key)}|size {size}|OpenColorIO {version}".encode()).hexdigest()[:16]
    memo = (str(folder), key, size, digest)
    path = _BAKED.get(memo)
    if path is not None and path.is_file():
        STATS["reused"] += 1
        return path
    path = folder / f"{key}-{size}-{digest}.cube"
    with _LOCK:
        if not path.is_file():
            folder.mkdir(parents=True, exist_ok=True)
            text = cube_text(key, size)
            handle, temporary = tempfile.mkstemp(prefix=".bake-", suffix=".cube", dir=folder)
            try:
                with os.fdopen(handle, "w", encoding="ascii", newline="\n") as stream:
                    stream.write(text)
                os.replace(temporary, path)
            except BaseException:
                Path(temporary).unlink(missing_ok=True)
                raise
            STATS["baked"] += 1
        else:
            STATS["reused"] += 1
        _BAKED[memo] = path
    return path


def _yuv_matrix(source, key: str) -> str:
    return _MATRICES.get(getattr(source, "color_space", "") or "", INPUT_SPACES[key][2])


def input_filters(source) -> str:
    """Filters (ending with a comma) that bring this source's picture into the working space, or "".

    The ONE hook of the shared graph (media_engine.source_colour_filters, right after decoding): the same text for
    the paused frame, live playback, cached ranges, proxies and the export. Rec.709 / sRGB sources and graphics get
    "" (their graph is unchanged, byte for byte); PQ / HLG with the natural look get today's chain, byte for byte."""
    if getattr(source, "media_type", "") == "Graphic":
        return ""
    key = input_space(source)
    if key in UNCHANGED:
        return ""
    if key in NATURAL_HDR:
        return _natural_hdr(source, key)
    try:
        path = lut_path(key)
    except Exception:  # noqa: BLE001 - a failed bake must not stop the render: the fallback below shows the picture.
        path = None
    if path is None:
        return _natural_hdr(source, _NATURAL[key]) if key in HDR_SPACES else ""
    import media_engine
    return (f"scale=in_color_matrix={_yuv_matrix(source, key)},format=gbrp16le,"
            f"lut3d=file={media_engine.lut_filter_path(str(path))}:interp=tetrahedral,format=gbrp,")


def _natural_hdr(source, key: str) -> str:
    """Today's zscale + tonemap chain. A file tagged with this transfer gets exactly the chain it had before; a file
    the owner marked as PQ / HLG by hand is read with that transfer."""
    import media_engine
    if (getattr(source, "color_transfer", "") or "") == _TRANSFER[key]:
        return media_engine.hdr_tone_map_filters(source)
    from types import SimpleNamespace
    return media_engine.hdr_tone_map_filters(SimpleNamespace(
        color_transfer=_TRANSFER[key], color_primaries=getattr(source, "color_primaries", "") or "bt2020",
        color_space=getattr(source, "color_space", "") or "bt2020nc"))


def proxy_matches(source) -> bool:
    """A preview proxy (proxies.make_proxy) tone-maps an HDR-tagged file with the natural chain, whatever the choice
    (so a later choice never leaves a stale proxy); every other proxy keeps the file's own colours and the graph
    converts it like the original. True when the proxy shows this source the way the original is shown; False for
    an HDR file the owner gave another look or space (the preview then reads the original)."""
    if not getattr(source, "is_hdr", False):
        return True
    return input_space(source) == detect(source)


__all__ = ["CACHE_DIR", "COLOR_INPUTS", "CUBE_SIZE", "DETECT_NAME", "HDR_SPACES", "INPUT_SPACES", "LUT_SPACES",
           "NATURAL_HDR", "STATS", "UNCHANGED", "WORKING_SPACE", "cube_text", "describe", "detect", "input_filters",
           "input_space", "lut_path", "lut_values", "name", "needs_transform", "ocio_version",
           "proxy_matches", "recipe", "warning"]
