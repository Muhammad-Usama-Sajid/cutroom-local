"""Inline editable child projects without baking media or losing alpha/clocks."""
import math
import os
import re
import shutil
import tempfile
import time
import uuid
from pathlib import Path

import file_moves
from composition_data import checked_project


def scoped(namespace, source_id):
    return "::".join((*namespace, source_id))


def graphic_sources(project, namespace=(), include_video=True):
    """Stable names for both dependency graphs and temporary graphic rasters."""
    if not include_video:
        return
    used = {c.source_id for c in project.clips if not c.is_group}
    for source in project.sources:
        if source.id not in used or source.media_type != "Graphic":
            continue
        if source.is_composition:
            yield from graphic_sources(checked_project(source.graphic.composition), (*namespace, source.id))
        elif source.graphic.kind not in ("null", "adjustment"):
            yield scoped(namespace, source.id), project, source


def highlighted(graphic) -> bool:
    """Whether a text graphic draws its spoken words in a highlight colour."""
    return bool(graphic is not None and graphic.kind == "text" and getattr(graphic, "highlight_color", "")
                and graphic.text.split())


# Rasters drawn side by side: 4, and up to 8 on a PC with more than 8 logical CPUs (a 21 s particle sequence is
# 637 full-canvas frames; the drawing and the PNG writer release Python's lock).
RASTER_WORKERS = max(4, min(8, (os.cpu_count() or 4) - 4))
RASTER_CACHE_LIMIT = 1500


def raster_items(key, source, width, height, fps=None, time_ms=None, draw=None):
    """(key, graphic, width, height, options) entries for a graphic source: the plain
    raster and, for a spoken-word caption, its highlight-coloured variant.

    An animated graphic (graphics_renderer.is_animated) becomes an image sequence
    covering its source duration at ``fps`` (options {"fps", "frames"}), or - for one
    paused frame - the single picture at ``time_ms`` of its own clock (options
    {"time_ms"}); a still graphic ignores both. ``draw`` (w, h): an animated graphic is drawn at that size with
    width x height as its logical canvas (options {"logical"}; decision 66); a still one ignores it."""
    from graphics_renderer import highlight_graphic, is_animated, sequence_frames
    options = {}
    if is_animated(source.graphic):
        if time_ms is not None:
            options = {"time_ms": float(time_ms)}
        elif fps is not None:
            options = {"fps": str(fps), "frames": sequence_frames(source.duration_ms, fps)}
    if draw is not None and tuple(draw) != (width, height) and is_animated(source.graphic):
        # Only animated graphics (a picture per frame): a still raster is drawn once, cut to its box and fitted
        # once, so drawing it smaller gains little - and plain text drawn smaller lands up to a pixel lower.
        options = {**options, "logical": (width, height)}
        width, height = draw
    items = [(key, source.graphic, width, height, options)]
    if highlighted(source.graphic):
        items.append((key + ":highlight", highlight_graphic(source.graphic), width, height, options))
    return items


def _digest_of(graphic, width, height, options):
    from graphics_renderer import raster_digest
    digest = raster_digest(graphic, width, height, fps=options.get("fps"), frames=options.get("frames"),
                           time_ms=options.get("time_ms"))
    if options.get("logical"):
        import hashlib
        digest = hashlib.sha1(f"{digest}:{tuple(options['logical'])}".encode("ascii")).hexdigest()[:24]
    return digest


def _place(part: Path, path: Path) -> None:
    """Move a finished raster into the cache. Another writer (a second Cutroom, the Self-Test) may have placed the
    same file a moment before: Windows then refuses the rename ("Access is denied") while the file is in use, and the
    file that is there is the same picture (the name is its content's digest), so it is kept."""
    try:
        os.replace(part, path)
    except PermissionError:
        if path.is_file() and path.stat().st_size > 0:
            return
        time.sleep(0.05)
        os.replace(part, path)


def _sequence_options(crop, options) -> dict:
    """render_sequence's keywords for an export's sequence (the faster writer) and a logical canvas."""
    keywords = {"fast_write": True} if crop else {}
    if options.get("logical"):
        keywords["logical"] = options["logical"]
    return keywords


def render_rasters(items, directory, temporary_paths, cancel_event, crop=False):
    """Render graphic rasters ``[(key, graphic, width, height[, options])]`` -> {key: path}.

    ``crop`` (exports and range renders): a still raster keeps only the box it draws in
    (graphics_renderer.render_graphic crop=True, cached as raster-<digest>-box.png; the graph pads it back
    to the canvas) and image sequences are written by the faster PNG writer (the same pixels). A spoken-word
    highlight raster keeps the whole canvas (its fit is the main picture's). Paused frames and live
    playback keep whole-canvas rasters.

    Up to RASTER_WORKERS render in parallel (QPainter on QImage is thread-safe).
    With media_engine.RASTER_CACHE_DIR set, rasters live there under their content
    digest and are reused by every later paused frame, range render and export
    (written to a .part file and renamed, so a half-written raster is never
    reused; pruned to RASTER_CACHE_LIMIT files); otherwise they are temporary
    files in ``directory`` listed in ``temporary_paths``.

    Options {"fps", "frames"} make an image sequence: a ``seq-<digest>`` folder of
    f%06d.png (complete when its ``.complete`` marker exists) whose pattern is the
    result; {"time_ms"} renders one frame of an animated graphic at that time."""
    import media_engine as engine
    from concurrent.futures import ThreadPoolExecutor
    from graphics_renderer import render_graphic, render_sequence
    cache_dir = engine.RASTER_CACHE_DIR
    results, jobs, sequences = {}, [], []
    for item in items:
        key, graphic, width, height = item[:4]
        options = item[4] if len(item) > 4 else {}
        digest = _digest_of(graphic, width, height, options)
        if "frames" in options:
            if cache_dir is not None:
                folder = Path(cache_dir) / f"seq-{digest}"
                if (folder / ".complete").is_file():
                    os.utime(folder / ".complete", None)
                    results[key] = str(folder / "f%06d.png")
                    continue
            else:
                folder = Path(tempfile.mkdtemp(prefix=".cutroom-sequence-", dir=directory))
                temporary_paths.append(folder)
            sequences.append((key, graphic, width, height, options, folder))
            continue
        boxed = crop and not str(key).endswith(":highlight")
        if cache_dir is not None:
            Path(cache_dir).mkdir(parents=True, exist_ok=True)
            path = Path(cache_dir) / (f"raster-{digest}-box.png" if boxed else f"raster-{digest}.png")
            if path.is_file() and path.stat().st_size > 0:
                results[key] = str(path)
                continue
        else:
            descriptor, name = tempfile.mkstemp(prefix=".cutroom-graphic-", suffix=".png", dir=directory)
            os.close(descriptor)
            path = Path(name)
            temporary_paths.append(path)
        jobs.append((key, graphic, width, height, options.get("time_ms", 0.0), path, boxed, options.get("logical")))

    def draw(graphic, width, height, path, time_ms, boxed, logical):
        if boxed or logical is not None:
            render_graphic(graphic, width, height, path, time_ms, crop=boxed, logical=logical)
        else:
            render_graphic(graphic, width, height, path, time_ms)

    def work(job):
        key, graphic, width, height, time_ms, path, boxed, logical = job
        if cache_dir is not None:
            part = path.with_name(f".{path.name}.{uuid.uuid4().hex}.part")
            try:
                draw(graphic, width, height, part, time_ms, boxed, logical)
                _place(part, path)
            finally:
                part.unlink(missing_ok=True)
        else:
            draw(graphic, width, height, path, time_ms, boxed, logical)
        return key, path

    # One render per cached file: two layers with the same look (a repeated step of a template) share a raster, and
    # two threads renaming onto one file is refused on Windows ("Access is denied" - found by the full suite).
    shared: dict[str, list] = {}
    unique = []
    for job in jobs:
        if cache_dir is not None and str(job[5]) in shared:
            shared[str(job[5])].append(job[0])
            continue
        shared[str(job[5])] = []
        unique.append(job)
    jobs = unique

    engine._check_cancel(cancel_event)
    workers = max(1, min(RASTER_WORKERS, os.cpu_count() or 1))
    for key, graphic, width, height, options, folder in sequences:
        if cache_dir is not None:
            # Rendered beside the final folder and moved into place complete, so a reader
            # never finds a half-written sequence.
            part = folder.with_name(f".{folder.name}.{uuid.uuid4().hex}.part")
            try:
                render_sequence(graphic, width, height, part, options["fps"], options["frames"], workers, cancel_event,
                                **_sequence_options(crop, options))
                engine._check_cancel(cancel_event)
                (part / ".complete").write_text("ok", encoding="ascii")
                if folder.is_dir():
                    shutil.rmtree(folder, ignore_errors=True)
                file_moves.replace(part, folder)  # A virus scanner's brief hold on the new folder is waited out.
            finally:
                if part.is_dir():
                    shutil.rmtree(part, ignore_errors=True)
        else:
            render_sequence(graphic, width, height, folder, options["fps"], options["frames"], workers, cancel_event,
                            **_sequence_options(crop, options))
            engine._check_cancel(cancel_event)
        results[key] = str(folder / "f%06d.png")
    if jobs:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(work, job) for job in jobs]
            for future in futures:
                key, path = future.result()
                results[key] = str(path)
                for twin in shared.get(str(path), ()):
                    results[twin] = str(path)
                engine._check_cancel(cancel_event)
    if cache_dir is not None:
        prune_raster_cache(cache_dir)
    return results


def prune_raster_cache(cache_dir, limit=None) -> int:
    """Keep the newest ``limit`` cached rasters (a sequence folder counts as one);
    returns how many were removed."""
    limit = RASTER_CACHE_LIMIT if limit is None else limit
    folder = Path(cache_dir)
    if not folder.is_dir():
        return 0
    entries = [p for p in folder.glob("raster-*.png") if p.is_file()]
    entries += [p / ".complete" for p in folder.glob("seq-*") if p.is_dir() and (p / ".complete").is_file()]
    entries.sort(key=lambda p: p.stat().st_mtime_ns, reverse=True)
    removed = 0
    for path in entries[limit:]:
        try:
            if path.name == ".complete":
                shutil.rmtree(path.parent, ignore_errors=True)
            else:
                path.unlink()
            removed += 1
        except OSError:
            pass
    return removed


def rasterize(project, directory, temporary_paths, cancel_event, crop=False):
    items = []
    for key, owner, source in graphic_sources(project):
        items.extend(raster_items(key, source, owner.width, owner.height, fps=owner.fps))
    return render_rasters(items, directory, temporary_paths, cancel_event, crop=crop)


# A filter graph's pieces: a '...' quoted option value (FFmpeg takes it literally), a backslash-escaped character,
# or plain text.
_GRAPH_PIECE = re.compile(r"'[^']*'|\\.|[^'\\]+|.", re.S)
_INSTANCE = re.compile(r"\b([A-Za-z_]\w*)@([A-Za-z_]\w*)")  # filter@name; a colour's alpha (black@0.5) is a number.


def rename_child_graph(graph: str, rename_label, prefix: str) -> str:
    """A child graph made unique inside its parent's: ``rename_label`` (a re.sub function) for every [pad label]
    outside quoted values, and ``prefix`` before every filter instance name (filter@name) the child defines,
    also where a quoted sendcmd command names it. A quoted value is never relabelled: sendcmd's "[expr]" flag inside
    c='...' is not a pad (renaming it broke every faded title inside a composition), and a child's
    colorchannelmixer@fx0_0 would otherwise share its name - and its sendcmd commands - with the parent's."""
    pieces = _GRAPH_PIECE.findall(graph)
    plain = [not piece.startswith("'") or len(piece) < 2 for piece in pieces]
    defined = {match.group(0) for piece, outside in zip(pieces, plain) if outside
               for match in _INSTANCE.finditer(piece)}

    def instance(match):
        return f"{match.group(1)}@{prefix}{match.group(2)}" if match.group(0) in defined else match.group(0)

    def outside_quotes(text):
        return _INSTANCE.sub(instance, re.sub(r"\[([^\[\]]+)\]", rename_label, text))
    out, run = [], []
    for piece, outside in zip(pieces, plain):
        if outside:
            run.append(piece)
            continue
        out.append(outside_quotes("".join(run)))
        run.clear()
        out.append(_INSTANCE.sub(instance, piece))
    out.append(outside_quotes("".join(run)))
    return "".join(out)


def inline(project, source, clip, width, height, offset, prefix, namespace,
           source_paths, bypass, video, audio, effect_window=None):
    """The child's whole graph inside the parent's. ``effect_window`` (child frame indices, from a parent that
    renders ONE frame) renders only those frames of the child: its stills are placed at the window and its
    effects run there alone (the same _window_seeks / render_window path a render part uses), and the child's
    clock is restored after the window's trim, so the parent crops it exactly as before."""
    import media_engine as engine
    child = checked_project(source.graphic.composition)
    # Keep the child's original clock and complete audio history. Its output is
    # cropped only after evaluation, exactly as an ordinary source In point is.
    child_width, child_height = engine._dimensions(child, height)
    seeks, offsets = ({}, {}) if effect_window is None else engine._window_seeks(child, effect_window[0])
    arguments, graph = engine._build_graph(child, child_width, child_height,
        source_paths=source_paths, bypass_effects=bypass, include_audio=audio,
        include_video=video, transparent_background=True,
        duration_ms=max(child.duration_ms, clip.out_ms), namespace=(*namespace, source.id),
        render_window=effect_window, clip_seeks=seeks, clip_offsets=offsets)
    def rename(match):
        label = match.group(1)
        if re.fullmatch(r"\d+:[av]:0", label):
            number, rest = label.split(":", 1)
            return f"[{int(number)+offset}:{rest}]"
        return f"[{prefix}{label}]"
    graph = rename_child_graph(graph, rename, prefix)
    if video:
        clock = math.lcm(child.frame_rate.numerator, 1000)
        restore = ""
        if effect_window is not None:  # The window's trim reset the clock to its first frame (_build_graph).
            start_tick = int(effect_window[0] * (clock / child.frame_rate))
            restore = f"setpts=PTS+{start_tick}," if start_tick else ""
        graph += (f";\n[{prefix}video]{restore}trim=start_pts={clip.in_ms*clock//1000}:"
                  f"end_pts={clip.out_ms*clock//1000},setpts=PTS-{clip.in_ms*clock//1000},"
                  f"setparams=range=full:colorspace=gbr[{prefix}sourcevideo]")
    if audio:
        graph += (f";\n[{prefix}audio]atrim=start_sample={clip.in_ms*48}:"
                  f"end_sample={clip.out_ms*48},asetpts=PTS-{clip.in_ms*48}[{prefix}sourceaudio]")
    count = sum(value == "-i" for value in arguments)
    return arguments, graph, count, f"[{prefix}sourcevideo]", f"[{prefix}sourceaudio]"
