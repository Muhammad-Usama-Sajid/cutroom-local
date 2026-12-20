"""Frame-domain preview intervals and dependency-aware prepared playback.

In/Out are half-open timeline milliseconds. Render the sequence samples in that
interval: ceil(In*rate) .. ceil(Out*rate). Audio uses the same frame-aligned
boundaries, rounded once to absolute 48 kHz sample indices. Never rebase clips.
"""
from dataclasses import dataclass
from itertools import islice
import math
import os
from pathlib import Path
import tempfile

from cache_ownership import SEGMENT_NAME, SOUND_NAME, cache_epoch, is_pinned, pinned_names, protect_paths
from frame_identity import _assets, _digest, lut_assets
import media_engine as engine

MAX_SEGMENTS = 64
MAX_WORKING_BYTES = 256 * 1024 * 1024
MAX_SEGMENT_CACHE_BYTES = 512 * 1024 * 1024
SPATIAL_EFFECTS = {"transform", "crop", "color", "fade", "mask", "blur", "lut", "chroma_key", "luma_key", "color_wheels", "curves", "hsl_secondary",
                   # Frame-local (grain hashes pixel + frame time, never a running state).
                   "sharpen", "vignette", "grain", "glow", "drop_shadow", "shake", "pixelate", "lens", "denoise", "flip",
                   "stylize", "corner_pin", "white_balance", "spotlight",
                   # The person mask is per frame (its temporal smoothing is baked into the PNGs).
                   "subject", "transform_3d"}


@dataclass(frozen=True)
class FrameRange:
    first: int
    stop: int

    @classmethod
    def from_ms(cls, project, start_ms, end_ms):
        if (type(start_ms) is not int or type(end_ms) is not int
                or not 0 <= start_ms < end_ms <= project.duration_ms):
            raise engine.MediaError("Timeline In / Out must select a nonempty interval inside the sequence.")
        first, stop = (math.ceil(t*project.frame_rate/1000) for t in (start_ms, end_ms))
        if first == stop:
            raise engine.MediaError("The selected interval contains no sequence frame. Move Timeline Out later.")
        return cls(first, stop)

    def start_ms(self, project):
        return self.first*1000/project.frame_rate

    def end_ms(self, project):
        return self.stop*1000/project.frame_rate


def range_identity(project, window, *, height=None, bypass_effects=False, epoch="0",
                   include_video=True, include_audio=True):
    """Conservative AUDIOVISUAL dependency region, including audio history.

    The actual range graph omits inactive visual effects. Audio is evaluated in
    the original graph, including preceding resampler/limiter history and its
    future lookahead. Until narrower audio dependencies are proven, all input
    media/timing/audio tracks remain dependencies. No nominal-FPS source buckets.
    ``include_video`` / ``include_audio`` give the picture-only identity of a
    segment (sound edits leave it alone) and the sound-only identity of a range.
    """
    width, output_height = engine._dimensions(project, height)
    from composition_rendering import graphic_sources
    paths = {key: f"graphic:{key}" for key, _owner, _source in graphic_sources(project)}
    inputs, graph = engine._build_graph(project, width, output_height, source_paths=paths,
        bypass_effects=bypass_effects, render_window=(window.first, window.stop),
        include_video=include_video, include_audio=include_audio)
    used = {clip.source_id for clip in project.clips}
    assets = type(project)()
    assets.sources = [s for s in project.sources if s.id in used]
    return _digest({"range_version": 3, "renderer": engine.RENDER_CACHE_VERSION,
        "epoch": epoch, "frames": [window.first, window.stop], "rate": str(project.fps),
        "logical_canvas": [project.width, project.height], "height": height,
        "bypass": bool(bypass_effects), "quality": "High", "inputs": inputs,
        "streams": [bool(include_video), bool(include_audio)],
        "graph": graph, "assets": _assets(assets), "luts": lut_assets(project)})


def destination_for(directory, key, height):
    path = Path(directory) / f"preview_{key}_{height or 'full'}.mp4"
    while is_pinned(directory, path.name):
        key = _digest({"key": key, "pinned": True})
        path = Path(directory) / f"preview_{key}_{height or 'full'}.mp4"
    return path


def publish(private, destination):
    if os.name == "nt":
        os.rename(private, destination)  # Atomic and never replaces a source.
    else:
        os.link(private, destination)
        Path(private).unlink()


def trim_segments(directory, *, keep=(), clear=False):
    """Only owned, unpinned artifacts (picture segments and range sounds) are
    disposable; unknown files stay intact."""
    directory = Path(directory)
    pinned = pinned_names(directory)
    kept = {Path(p).name for p in keep}
    paths = sorted((p for pattern in ("segment_*.nut", "sound_*.nut") for p in directory.glob(pattern)
        if (SEGMENT_NAME.fullmatch(p.name) or SOUND_NAME.fullmatch(p.name))
        and p.name not in pinned and not p.is_symlink()),
        key=lambda p: p.stat().st_mtime_ns, reverse=True)
    total = sum(p.stat().st_size for p in paths if p.name in kept)
    count = len(kept)
    for path in paths:
        if path.name in kept:
            continue
        size = path.stat().st_size
        if clear or count >= MAX_SEGMENTS or total+size > MAX_SEGMENT_CACHE_BYTES:
            path.unlink(missing_ok=True)
        else:
            total += size
            count += 1


def segment_windows(project, window):
    step = max(1, round(project.frame_rate*2))
    current = window.first
    while current < window.stop:
        stop = min(window.stop, (current//step+1)*step)
        yield FrameRange(current, stop)
        current = stop


def _encode_segments(project, segments, sound, destination, scratch, window, cancel_event, progress, video_encoder=None):
    """Decode lossless picture parts and the range's sound, rebuild continuous
    clocks, encode AAC exactly once.

    Concat demuxer timestamps are not assumed exact: video uses its absolute
    decoded frame count and audio its sample count (the sound file holds the
    range's samples, rounded once at ABSOLUTE global indices).
    """
    manifest = scratch / "segments.ffconcat"
    manifest.write_text("ffconcat version 1.0\n" + "".join(
        "file '" + p.resolve().as_posix().replace("'", "'\\''") + "'\n" for p in segments), encoding="utf-8")
    clock = math.lcm(project.frame_rate.numerator, 1000)
    tick = int(clock/project.frame_rate)
    duration = min(window.end_ms(project), project.duration_ms)-window.start_ms(project)
    preset = engine.EXPORT_PRESETS["High"]
    command = [engine.discover_tools()[0], "-hide_banner", "-v", "error", "-nostdin",
        "-filter_threads", str(engine.BACKGROUND_FILTER_THREADS), "-f", "concat", "-safe", "0", "-i", str(manifest),
        "-i", str(sound), "-map", "0:v:0", "-map", "1:a:0", "-map_metadata", "-1",
        "-vf", f"settb=1/{clock},setpts=N*{tick},setparams=range=limited:color_primaries=bt709:color_trc=bt709:colorspace=bt709",
        "-af", "asettb=1/48000,asetpts=N",
        *(engine._hardware_video_args(video_encoder) if video_encoder else
          ["-c:v", "libx264", "-preset", preset["preset"], "-crf", str(preset["crf"]),
           "-threads", "2", "-pix_fmt", "yuv420p"]),
        "-r", str(project.fps), "-fps_mode", "cfr",
        "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709", "-color_range", "tv",
        "-c:a", "aac", "-b:a", preset["audio_bitrate"], "-ar", "48000", "-ac", "2",
        "-movflags", "+faststart", "-progress", "pipe:1", "-nostats", str(destination)]
    engine._run_render(command, duration, scratch / "encode.log", cancel_event, progress)


def _render_segments(project, window, directory, scratch, options, cancel_event, progress, video_encoder=None):
    windows = list(islice(segment_windows(project, window), MAX_SEGMENTS+1))
    width, height = engine._dimensions(project, options["height"])
    raw_estimate = math.ceil((window.stop-window.first)*width*height*1.5
                            + (window.stop-window.first)*48000/project.frame_rate*8)
    grid = max(1, round(project.frame_rate*2))*48000/project.frame_rate
    if (len(windows) > MAX_SEGMENTS or raw_estimate > MAX_WORKING_BYTES or grid.denominator != 1
            or any(s.is_composition for s in project.sources)
            or project.motion_blur_samples > 1
            or any(e.enabled and e.kind not in SPATIAL_EFFECTS for c in project.clips for e in c.effects)):
        return None  # Correct direct graph fallback for unproven temporal dependencies/large working sets.
    if __import__("shutil").disk_usage(directory).free < raw_estimate+16*1024*1024:
        return None
    paths, rendered, reused = [], 0, 0

    def cached(kind, key, temporary_name, render, dependencies):
        """Reuse ``<kind>_<key>.nut`` or render it into the scratch folder and publish it;
        returns (path, rendered)."""
        path = directory / f"{kind}_{key}.nut"
        while is_pinned(directory, path.name):
            key = _digest({"key": key, "pinned": True})
            path = directory / f"{kind}_{key}.nut"
        if path.is_file() and not path.is_symlink() and path.stat().st_size:
            os.utime(path, None)
            return path, False
        temporary = scratch / temporary_name
        before = dependencies()
        render(temporary)
        engine._check_cancel(cancel_event)
        if options["epoch"] != cache_epoch(directory) or before != dependencies() or is_pinned(directory, path.name):
            raise engine.RenderCancelled("Segment dependencies changed. Prepare again.")
        try:
            publish(temporary, path)
        except FileExistsError:
            if is_pinned(directory, path.name):
                raise engine.RenderCancelled("Segment became source media. Prepare again.")
        return path, True

    # Picture segments: keyed by their picture-only dependencies, so a sound edit (gain,
    # fades, ducking, buses) never re-renders them.
    for index, part in enumerate(windows):
        engine._check_cancel(cancel_event)
        picture_dependencies = lambda part=part: range_identity(project, part, include_audio=False, **options)
        path, fresh = cached("segment", _digest({"segment_format": "ffv1-yuv420p-nut-v3",
                                                 "dependencies": picture_dependencies()}),
                             f"segment-{index}.nut",
                             lambda temporary, index=index, part=part: engine.render_project(
                                 project, temporary, height=options["height"], bypass_effects=options["bypass_effects"],
                                 frame_window=(part.first, part.stop), intermediate=True, sound=False,
                                 cancel_event=cancel_event,
                                 progress=(lambda value, index=index: progress(round((index+value/100)*80/len(windows))))
                                 if progress else None),
                             picture_dependencies)
        rendered += fresh
        reused += not fresh
        paths.append(path)
        trim_segments(directory, keep=paths)
    # The range's sound once (not per segment: every segment used to decode the whole
    # sequence's sound for its exact mix history), keyed by sound-only dependencies.
    engine._check_cancel(cancel_event)
    sound_dependencies = lambda: range_identity(project, window, include_video=False, **options)
    sound, rendered_sound = cached("sound", _digest({"sound_format": "pcm-f32-nut-v1", "dependencies": sound_dependencies()}),
                                   "sound.nut",
                                   lambda temporary: engine.render_project(
                                       project, temporary, height=options["height"], bypass_effects=options["bypass_effects"],
                                       frame_window=(window.first, window.stop), intermediate=True, picture=False,
                                       cancel_event=cancel_event,
                                       progress=(lambda value: progress(80+value//12)) if progress else None),
                                   sound_dependencies)
    paths.append(sound)
    _encode_segments(project, paths[:-1], sound, scratch / "prepared.mp4", scratch, window, cancel_event,
                     (lambda value: progress(89+value//10)) if progress else None, video_encoder)
    trim_segments(directory, keep=paths)
    return rendered, reused, rendered_sound


@dataclass(frozen=True)
class PreparedPreview:
    path: Path
    window: FrameRange
    cache_hit: bool = False
    rendered_segments: int = 0
    reused_segments: int = 0
    rendered_sound: bool = False


def prepare_range(project, window, directory, *, height=None, bypass_effects=False,
                  cancel_event=None, progress=None, use_segments=True, video_encoder=None):
    """Blocking worker operation; original sources are read-only throughout.

    ``video_encoder`` optionally names a verified hardware H.264 encoder for the
    final preview MP4 only; lossless segments are encoder-independent and
    shared. The prepared file is keyed by encoder so software and hardware
    previews never replace each other.
    """
    engine._check_cancel(cancel_event)
    project.validate()
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    from composition_data import iter_sources
    protect_paths(directory, (s.path for s in iter_sources(project)))
    epoch = cache_epoch(directory)
    options = dict(height=height, bypass_effects=bypass_effects, epoch=epoch)
    key = range_identity(project, window, **options)
    final_key = _digest({"range": key, "video_encoder": video_encoder}) if video_encoder else key
    destination = destination_for(directory, final_key, height)
    if destination.is_file() and not destination.is_symlink() and destination.stat().st_size:
        return PreparedPreview(destination, window, True)
    with tempfile.TemporaryDirectory(prefix=".range-", dir=directory) as scratch:
        scratch = Path(scratch)
        private = scratch / "prepared.mp4"
        result = (_render_segments(project, window, directory, scratch, options, cancel_event, progress, video_encoder)
                  if use_segments else None)
        if result is None:
            engine.render_project(project, private, height=height, bypass_effects=bypass_effects,
                cancel_event=cancel_event, progress=progress, frame_window=(window.first, window.stop),
                video_encoder=video_encoder)
        engine._check_cancel(cancel_event)
        if epoch != cache_epoch(directory) or key != range_identity(project, window, **options):
            raise engine.RenderCancelled("Preview dependencies changed while rendering. Prepare the updated range.")
        destination = destination_for(directory, final_key, height)
        try:
            publish(private, destination)
        except FileExistsError:
            if is_pinned(directory, destination.name):
                raise engine.RenderCancelled("The preview became source media. Prepare again safely.")
        return PreparedPreview(destination, window, False, *(result or (0, 0, False)))
