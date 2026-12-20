"""Final Cut Pro 7 XML (xmeml v4) export, the XML that Premiere Pro, DaVinci
Resolve and others import. Written with the standard library only.

Times are whole frames at the sequence rate (timebase + NTSC flag for 23.976,
29.97 and 59.94). Each video track maps to a video track; a picture clip's
sound goes to a matching audio track (unlinked clips excluded); audio tracks
map one-to-one. Constant speed is written as a Time Remap filter. Generated
layers (titles, shapes, compositions, adjustment layers) have no media file and
are left out (reported). Timeline markers become sequence markers.
"""

from __future__ import annotations

from collections import Counter
from fractions import Fraction
from pathlib import Path
import xml.etree.ElementTree as ET


def _rate(project):
    rate = Fraction(project.frame_rate)
    ntsc = rate.denominator == 1001
    timebase = round(float(rate))
    return float(rate), timebase, ntsc


def _rate_element(parent, timebase, ntsc):
    rate = ET.SubElement(parent, "rate")
    ET.SubElement(rate, "timebase").text = str(timebase)
    ET.SubElement(rate, "ntsc").text = "TRUE" if ntsc else "FALSE"
    return rate


def _text(parent, tag, value):
    ET.SubElement(parent, tag).text = str(value)


def project_to_xml(project) -> tuple[str, dict]:
    fps, timebase, ntsc = _rate(project)
    frames = lambda ms: round(ms * fps / 1000)
    skipped = Counter()
    root = ET.Element("xmeml", version="4")
    sequence = ET.SubElement(root, "sequence", id="sequence-1")
    _text(sequence, "name", project.name)
    _text(sequence, "duration", frames(project.duration_ms))
    _rate_element(sequence, timebase, ntsc)
    timecode = ET.SubElement(sequence, "timecode")
    _rate_element(timecode, timebase, ntsc)
    _text(timecode, "string", "00:00:00;00" if ntsc else "00:00:00:00")
    _text(timecode, "frame", 0)
    _text(timecode, "displayformat", "NDF")
    media = ET.SubElement(sequence, "media")
    video = ET.SubElement(media, "video")
    video_format = ET.SubElement(ET.SubElement(video, "format"), "samplecharacteristics")
    _rate_element(video_format, timebase, ntsc)
    _text(video_format, "width", project.width)
    _text(video_format, "height", project.height)
    _text(video_format, "pixelaspectratio", "square")
    audio = ET.SubElement(media, "audio")
    _text(audio, "numOutputChannels", 2)
    files, counter = {}, Counter()

    def file_element(parent, source):
        if source.id in files:
            ET.SubElement(parent, "file", id=files[source.id])
            return
        files[source.id] = f"file-{len(files) + 1}"
        element = ET.SubElement(parent, "file", id=files[source.id])
        _text(element, "name", Path(source.path).name)
        _text(element, "pathurl", Path(source.path).resolve().as_uri().replace("file:///", "file://localhost/", 1))
        _rate_element(element, timebase, ntsc)
        _text(element, "duration", frames(source.duration_ms))
        file_media = ET.SubElement(element, "media")
        if source.has_video:
            sample = ET.SubElement(ET.SubElement(file_media, "video"), "samplecharacteristics")
            _text(sample, "width", source.width)
            _text(sample, "height", source.height)
        if source.has_audio:
            _text(ET.SubElement(file_media, "audio"), "channelcount", 2)

    def clip_item(track_element, clip, source, kind):
        counter["clipitem"] += 1
        item = ET.SubElement(track_element, "clipitem", id=f"clipitem-{counter['clipitem']}")
        _text(item, "name", clip.label or source.name)
        _text(item, "enabled", "TRUE" if getattr(clip, "enabled", True) else "FALSE")
        _text(item, "duration", frames(source.duration_ms))
        _rate_element(item, timebase, ntsc)
        start = frames(clip.start_ms)
        _text(item, "start", start)
        _text(item, "end", start + frames(clip.duration_ms))
        _text(item, "in", frames(clip.in_ms))
        _text(item, "out", frames(clip.out_ms))
        file_element(item, source)
        if kind == "audio":
            source_track = ET.SubElement(item, "sourcetrack")
            _text(source_track, "mediatype", "audio")
            _text(source_track, "trackindex", 1)
        speed = float(getattr(clip, "speed", 1.0))
        if speed != 1.0:
            effect = ET.SubElement(ET.SubElement(item, "filter"), "effect")
            for tag, value in (("name", "Time Remap"), ("effectid", "timeremap"), ("effectcategory", "motion"),
                               ("effecttype", "motion"), ("mediatype", "video")):
                _text(effect, tag, value)
            for parameter_id, value in (("variablespeed", 0), ("speed", round(speed * 100, 4)),
                                        ("reverse", "FALSE"), ("frameblending", "FALSE")):
                parameter = ET.SubElement(effect, "parameter")
                _text(parameter, "parameterid", parameter_id)
                _text(parameter, "name", parameter_id)
                _text(parameter, "value", value)

    top = [c for c in project.clips if not c.is_group and not c.parent_id]
    nested = sum(1 for c in project.clips if c.parent_id and not c.is_group)
    if nested:
        skipped["layer inside a visual group"] += nested
    sound_tracks = []
    for track in project.tracks:
        clips = sorted((c for c in top if c.track_id == track.id), key=lambda c: c.start_ms)
        if track.kind == "Video":
            element = ET.SubElement(video, "track")
            for clip in clips:
                source = project.source(clip.source_id)
                if source.media_type == "Graphic":
                    skipped[f"generated layer ({source.graphic.kind if source.graphic else 'graphic'})"] += 1
                    continue
                clip_item(element, clip, source, "video")
            sounding = [c for c in clips if c.sound and project.source(c.source_id).has_audio
                        and project.source(c.source_id).media_type != "Graphic"]
            if sounding:
                sound_tracks.append(sounding)
        else:
            sound_tracks.append(clips)
    for clips in sound_tracks:
        element = ET.SubElement(audio, "track")
        for clip in clips:
            clip_item(element, clip, project.source(clip.source_id), "audio")
    for marker in sorted(project.markers, key=lambda m: m.position_ms):
        element = ET.SubElement(sequence, "marker")
        _text(element, "name", marker.name)
        _text(element, "in", frames(marker.position_ms))
        _text(element, "out", -1)
    ET.indent(root)
    body = ET.tostring(root, encoding="unicode")
    return '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE xmeml>\n' + body + "\n", dict(skipped)
