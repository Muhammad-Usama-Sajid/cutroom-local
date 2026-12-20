"""A paused frame's FFmpeg filter graph, run in this process (order of work step 8: "instead of starting FFmpeg per
frame"). Starting FFmpeg costs about 150 ms on the owner's PC before it does any work; here the same graph text
runs in libavfilter through PyAV (the same FFmpeg 9 libraries), fed with the persistent decoders' frames
(frame_server.py) and the graphic rasters, so a paused frame needs no process at all.

The graph text is parsed the way libavfilter parses it (av_get_token's quoting and escaping, chains, labels, pads
linked in order), and every input is given the buffer parameters FFmpeg's command line gives it (time base,
size, pixel format, aspect, colour space and range, frame rate); the output is converted to the pixel format the
command line asked for. Anything else - an input with seeking or other options, a source this module does not
read - raises Unsupported and render_frame starts FFmpeg as before. Tests compare both paths pixel for pixel.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from fractions import Fraction
import logging
from pathlib import Path
import re

ENABLED = True
THREADS = 4  # media_engine.RENDER_FILTER_THREADS, as -filter_complex_threads gives FFmpeg.
STATS = {"in_process": 0, "ffmpeg": 0}  # Paused frames run here / left to FFmpeg (tests, the profile).
_WHITESPACE = " \n\t\r"
_LIBRARIES_MATCH: bool | None = None  # The first graph compares PyAV's libraries with the command line's.
_LOG = logging.getLogger("cutroom.frame_graph")


class _NoLock:
    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False


_NO_LOCK = _NoLock()


class Unsupported(Exception):
    """This graph or one of its inputs needs FFmpeg's command line."""


# ----------------------------------------------------------------------------- parsing (libavfilter's rules)
def _token(text: str, position: int, terminators: str) -> tuple[str, int]:
    """av_get_token: skip leading whitespace; backslash escapes one character; '...' quotes; stop at a terminator;
    trailing unescaped whitespace is dropped."""
    while position < len(text) and text[position] in _WHITESPACE:
        position += 1
    out: list[str] = []
    end = 0  # Length of ``out`` that is protected from the trailing-whitespace trim.
    while position < len(text) and text[position] not in terminators:
        character = text[position]
        position += 1
        if character == "\\" and position < len(text):
            out.append(text[position])
            position += 1
            end = len(out)
        elif character == "'":
            while position < len(text) and text[position] != "'":
                out.append(text[position])
                position += 1
            if position < len(text):
                position += 1
                end = len(out)
        else:
            out.append(character)
    while len(out) > end and out[-1] in _WHITESPACE:
        out.pop()
    return "".join(out), position


@dataclass
class FilterSpec:
    name: str
    args: str | None
    inputs: list[str] = field(default_factory=list)   # Labels of the first input pads, in order.
    outputs: list[str] = field(default_factory=list)  # Labels of the first output pads, in order.


def _labels(text: str, position: int) -> tuple[list[str], int]:
    labels = []
    while True:
        while position < len(text) and text[position] in _WHITESPACE:
            position += 1
        if position >= len(text) or text[position] != "[":
            return labels, position
        close = text.find("]", position)
        if close < 0:
            raise Unsupported("an unterminated pad label")
        labels.append(text[position + 1:close])
        position = close + 1


def parse(text: str) -> list[list[FilterSpec]]:
    """Chains (separated by ';') of filters (separated by ',') with their pad labels."""
    chains, position = [], 0
    while True:
        chain = []
        while True:
            inputs, position = _labels(text, position)
            name, position = _token(text, position, "=,;[")
            if not name:
                raise Unsupported("a filter without a name")
            args = None
            if position < len(text) and text[position] == "=":
                args, position = _token(text, position + 1, "[],;")
            outputs, position = _labels(text, position)
            chain.append(FilterSpec(name, args, inputs, outputs))
            while position < len(text) and text[position] in _WHITESPACE:
                position += 1
            if position < len(text) and text[position] == ",":
                position += 1
                continue
            break
        chains.append(chain)
        if position < len(text) and text[position] == ";":
            position += 1
            while position < len(text) and text[position] in _WHITESPACE:
                position += 1
            if position < len(text):
                continue
        if position >= len(text):
            return chains
        raise Unsupported(f"unexpected text in the graph at {position}")


# ----------------------------------------------------------------------------- inputs
@dataclass
class Source:
    """An input as FFmpeg's command line would give it to the graph: its frames and buffer parameters."""
    frames: list
    time_base: Fraction
    frame_rate: Fraction
    aspect: Fraction | None = None  # The stream's sample aspect ratio (decoded frames carry it from there).
    shift: int = 0  # Ticks subtracted from each frame's timestamp while it is pushed.
    lock: object = None  # Held while frames shared with a decoder are pushed (their timestamp moves briefly).


def command_inputs(arguments: list[str]) -> list[tuple[list[str], str]]:
    """[(options, path)] for each "-i" of a command's input arguments."""
    inputs, options, index = [], [], 0
    while index < len(arguments):
        if arguments[index] == "-i":
            inputs.append((options, arguments[index + 1]))
            options, index = [], index + 2
        else:
            options.append(arguments[index])
            index += 1
    if options:
        raise Unsupported("options after the last input")
    return inputs


# Pictures decoded in this process as FFmpeg's image2 demuxer gives them (one frame at time 0): the raster cache's
# PNGs, and the photos of a slideshow (JPEG, BMP, WebP) - the same libavcodec decoders as the command line's, proven
# pixel-identical by tests/test_frame_server.py (review of 164911f, item 82: a JPEG used to send the whole frame to
# FFmpeg).
STILL_SUFFIXES = (".png", ".jpg", ".jpeg", ".bmp", ".webp")


def still_source(path: str) -> Source:
    """A picture input (a graphic raster) decoded as FFmpeg's image2 demuxer gives it: one frame at time 0."""
    import av
    with av.open(path) as container:
        stream = container.streams.video[0]
        frame = next(container.decode(stream))
        return Source([frame], Fraction(stream.time_base), Fraction(stream.average_rate or 25),
                      Fraction(stream.sample_aspect_ratio) if stream.sample_aspect_ratio else None)


def _buffer_args(source: Source) -> str:
    frame = source.frames[0]
    aspect = source.aspect or Fraction(0, 1)
    return (f"video_size={frame.width}x{frame.height}:pix_fmt={frame.format.name}:"
            f"time_base={source.time_base.numerator}/{source.time_base.denominator}:"
            f"pixel_aspect={aspect.numerator}/{aspect.denominator or 1}:"
            f"frame_rate={source.frame_rate.numerator}/{source.frame_rate.denominator}:"
            f"colorspace={int(frame.colorspace)}:range={int(frame.color_range)}")


# ----------------------------------------------------------------------------- the libraries
def cli_library_versions() -> dict[str, tuple[int, int]]:
    """{library: (major, minor)} of libavutil and libavfilter as ``ffmpeg -version`` reports them for the build on
    the command line (its lines read "libavfilter    12.  1.102 / 12.  1.102")."""
    import subprocess
    import proc_guard
    import media_engine as engine
    ffmpeg, _ffprobe = engine.discover_tools()
    output = proc_guard.run([ffmpeg, "-hide_banner", "-version"], capture_output=True, text=True, timeout=30,
                            **engine._process_options()).stdout
    return {name: (int(major), int(minor))
            for name, major, minor in re.findall(r"^(libavutil|libavfilter)\s+(\d+)\.\s*(\d+)\.", output, re.MULTILINE)}


def libraries_match() -> bool:
    """Once per process: PyAV's libavfilter and libavutil must be the command line's major.minor, or a paused
    frame filtered here could differ from the export (another FFmpeg on PATH, say; the same version in an LGPL
    build only lacks filters, which raise Unsupported). On a mismatch, or when the versions cannot be read, the
    graph is turned off (ENABLED) and a warning logged once; the persistent decoders still serve their frames
    to FFmpeg's command line."""
    global _LIBRARIES_MATCH, ENABLED
    if _LIBRARIES_MATCH is None:
        try:
            import av
            own = {name: tuple(av.library_versions[name][:2]) for name in ("libavutil", "libavfilter")}
            cli = cli_library_versions()
            _LIBRARIES_MATCH = all(cli.get(name) == own[name] for name in own)
            detail = "; ".join(f"{name} {own[name][0]}.{own[name][1]} in PyAV, "
                               f"{'.'.join(map(str, cli[name])) if name in cli else 'unknown'} on the command line"
                               for name in own)
        except Exception as error:  # noqa: BLE001 - versions unknown: the command line renders paused frames
            _LIBRARIES_MATCH, detail = False, str(error)
        if not _LIBRARIES_MATCH:
            ENABLED = False
            _LOG.warning("Paused frames are filtered by FFmpeg's command line: PyAV's FFmpeg libraries are not the "
                         "command line's version (%s).", detail)
    return _LIBRARIES_MATCH


# ----------------------------------------------------------------------------- running
def run(arguments: list[str], graph_text: str, sources: dict[int, Source], *, output_label: str = "video",
        pix_fmt: str = "rgb24", cancel_event=None):
    """The first frame of ``output_label`` as a VideoFrame in ``pix_fmt``. ``sources`` gives the frames of inputs
    that are not plain picture files (keyed by input index)."""
    import av
    import av.filter
    if not ENABLED:
        raise Unsupported("turned off")
    if not libraries_match():
        raise Unsupported("PyAV's FFmpeg libraries are not the command line's version")
    inputs = command_inputs(arguments)
    for index, (options, path) in enumerate(inputs):
        if index in sources:
            continue
        if [option for option in options if option != "-threads" and not option.isdigit()] or \
                Path(path).suffix.lower() not in STILL_SUFFIXES:
            raise Unsupported(f"input {index} needs FFmpeg ({' '.join(options)} {Path(path).name})")
        sources[index] = still_source(path)
    chains = parse(graph_text)
    graph = av.filter.Graph()
    graph.threads = THREADS
    buffers: dict[int, object] = {}
    produced: dict[str, tuple[object, int]] = {}  # label -> (filter, output pad)
    wanted: list[tuple[str, object, int]] = []     # (label, filter, input pad) to link once every label is known
    nodes = []
    for chain in chains:
        previous = None
        for spec in chain:
            try:
                node = graph.add(spec.name, spec.args)
            except Exception as error:  # noqa: BLE001 - an unknown filter or option: FFmpeg's command line
                raise Unsupported(f"{spec.name}: {error}") from error
            nodes.append(node)
            free_inputs = list(range(len(node.inputs)))
            for pad, label in enumerate(spec.inputs):
                if pad >= len(node.inputs):
                    raise Unsupported(f"{spec.name} has fewer inputs than labels")
                wanted.append((label, node, pad))
                free_inputs.remove(pad)
            if previous is not None:
                prev_node, prev_free = previous
                for pad in free_inputs:
                    if not prev_free:
                        raise Unsupported(f"{spec.name}: an input with nothing before it")
                    prev_node.link_to(node, prev_free.pop(0), pad)
                free_inputs = []
                if prev_free:
                    raise Unsupported("a filter output that goes nowhere")
            elif free_inputs:
                raise Unsupported(f"{spec.name}: an unlabelled input at the start of a chain")
            free_outputs = list(range(len(node.outputs)))
            for pad, label in enumerate(spec.outputs):
                if pad >= len(node.outputs):
                    raise Unsupported(f"{spec.name} has fewer outputs than labels")
                produced[label] = (node, pad)
                free_outputs.remove(pad)
            previous = (node, free_outputs)
        if previous is not None and previous[1]:
            raise Unsupported("an unlabelled output at the end of a chain")
    for label, node, pad in wanted:
        if label in produced:
            source_node, source_pad = produced.pop(label)
            source_node.link_to(node, source_pad, pad)
            continue
        stream = label.split(":")
        if not stream[0].isdigit() or (len(stream) > 1 and stream[1] != "v") or (len(stream) > 2 and stream[2] != "0"):
            raise Unsupported(f"the input label [{label}]")
        index = int(stream[0])
        if index not in sources or index in buffers:
            raise Unsupported(f"input {index} used twice or missing")
        buffers[index] = graph.add("buffer", _buffer_args(sources[index]))
        buffers[index].link_to(node, 0, pad)
    if set(produced) != {output_label}:
        raise Unsupported(f"outputs {sorted(produced)}")
    last_node, last_pad = produced[output_label]
    converter = graph.add("format", pix_fmt)  # -pix_fmt on the output.
    last_node.link_to(converter, last_pad, 0)
    sink = graph.add("buffersink")
    converter.link_to(sink, 0, 0)
    try:
        graph.configure()
    except Exception as error:  # noqa: BLE001
        raise Unsupported(f"the graph did not configure: {error}") from error
    for index, buffer in buffers.items():
        source = sources[index]
        if cancel_event is not None and cancel_event.is_set():
            from media_engine import RenderCancelled
            raise RenderCancelled("Paused frame cancelled.")
        with source.lock or _NO_LOCK:
            for frame in source.frames:
                original = frame.pts
                frame.pts = original - source.shift
                try:
                    buffer.push(frame)  # The buffer keeps its own reference; the timestamp is restored below.
                finally:
                    frame.pts = original
        buffer.push(None)
    while True:
        try:
            return sink.pull()
        except BlockingIOError:
            raise Unsupported("the graph wants more input than a paused frame has") from None
        except EOFError:
            raise Unsupported("the graph produced no frame") from None


__all__ = ["ENABLED", "STATS", "FilterSpec", "Source", "Unsupported", "cli_library_versions", "command_inputs",
           "libraries_match", "parse", "run", "still_source"]
