"""Interchange import (plan v2 Phase C): round trips through Cutroom's own exporters, hand-written FCPXML and EDL,
hostile files refused in plain words, the report of left-out effects, and one undo for the new sequence."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest

from edl import project_to_edl
import interchange_import as ii
from otio_export import project_to_otio
from project import Editor, Project, Source
from xml_export import project_to_xml

FRAME_MS = 34  # One frame at 30 fps, rounded up.


def _source(folder, source_id, name, media_type, duration_ms, video, audio):
    return Source(source_id, str(Path(folder) / name), name, media_type, duration_ms, video, audio,
                  1920 if video else 0, 1080 if video else 0, 30.0 if video else 0.0)


def _project(folder) -> Editor:
    """Two video tracks, an audio track, a speed clip and markers."""
    editor = Editor(Project.new("Round trip"))
    editor.set_sequence_settings(width=1920, height=1080, fps=30)
    talk = editor.add_source(_source(folder, "src-talk", "talk.mp4", "Video", 60000, True, True))
    broll = editor.add_source(_source(folder, "src-broll", "broll.mp4", "Video", 30000, True, False))
    music = editor.add_source(_source(folder, "src-music", "music.wav", "Audio", 60000, False, True))
    editor.add_clip(talk, "v1", start_ms=0, in_ms=0, duration_ms=10000)
    fast = editor.add_clip(talk, "v1", start_ms=10000, in_ms=20000, duration_ms=10000)
    editor.set_clip_speed(fast, 2.0)
    editor.add_clip(broll, "v2", start_ms=3000, in_ms=1000, duration_ms=4000)
    editor.add_clip(music, "a1", start_ms=0, in_ms=0, duration_ms=15000)
    editor.add_marker(5000, "Chapter", "red", 0, "first part")
    editor.add_marker(8000, "Range", "green", 1000, "")
    return editor


def _layout(project, kinds=("Video", "Audio")):
    """{(kind, index of the track among its kind): [(media, start, in, duration, speed, sound)]} of the active
    sequence."""
    result = {}
    for kind in kinds:
        for index, track in enumerate([t for t in project.tracks if t.kind == kind]):
            clips = sorted((c for c in project.clips if c.track_id == track.id), key=lambda c: c.start_ms)
            if clips:
                result[(kind, index)] = [(os.path.normcase(str(Path(project.source(c.source_id).path).resolve())),
                                          c.start_ms, c.in_ms, c.duration_ms, c.speed,
                                          c.sound and project.source(c.source_id).has_audio
                                          if kind == "Video" else True) for c in clips]
    return result


class RoundTripTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="cutroom-interchange-"))
        self.addCleanup(shutil.rmtree, self.folder, ignore_errors=True)
        self.editor = _project(self.folder)
        self.original = self.editor.project

    def _import(self, text, suffix, **kwargs):
        path = self.folder / f"exported{suffix}"
        path.write_text(text, encoding="utf-8")
        editor = Editor(self.original)
        name = editor.import_timeline(str(path), **kwargs)
        return editor, name

    def _assert_same(self, imported, expected):
        self.assertEqual(set(imported), set(expected), (imported, expected))
        for key, clips in expected.items():
            self.assertEqual(len(imported[key]), len(clips), key)
            for got, want in zip(imported[key], clips):
                self.assertEqual(got[0], want[0])
                for position in (1, 2, 3):
                    self.assertLessEqual(abs(got[position] - want[position]), FRAME_MS, (key, got, want))
                self.assertAlmostEqual(got[4], want[4], places=3)
                self.assertEqual(got[5], want[5], (key, got, want))

    def test_otio_round_trip_keeps_clips_speed_sound_and_markers(self):
        text, _skipped = project_to_otio(self.original)
        editor, name = self._import(text, ".otio")
        project = editor.project
        self.assertEqual(name, "exported")
        self.assertEqual(project.sequence_name, "exported")
        self.assertEqual(project.sequence_names, ["Sequence 1", "exported"])
        self._assert_same(_layout(project), _layout(self.original))
        self.assertEqual((project.width, project.height, project.fps), (1920, 1080, 30))
        markers = [(m.position_ms, m.name, m.color, m.duration_ms, m.comment) for m in project.markers]
        self.assertEqual(markers, [(5000, "Chapter", "red", 0, "first part"), (8000, "Range", "green", 1000, "")])
        self.assertEqual(len(project.sources), 3)  # The media already in the bin is reused, not added again.
        self.assertTrue(editor.last_import_report[0].startswith("Read 4 clips"), editor.last_import_report)

    def test_fcp7_xml_round_trip(self):
        text, _skipped = project_to_xml(self.original)
        editor, _name = self._import(text, ".xml")
        self._assert_same(_layout(editor.project), _layout(self.original))
        self.assertEqual([m.position_ms for m in editor.project.markers], [5000, 8000])

    def test_edl_round_trip_of_v1_and_a1(self):
        text, _skipped = project_to_edl(self.original)
        editor, _name = self._import(text, ".edl")
        expected = _layout(self.original)
        expected.pop(("Video", 1))  # The EDL carries V1 and the first two audio tracks only.
        self._assert_same(_layout(editor.project), expected)

    def test_new_media_is_added_and_missing_files_are_marked(self):
        text, _skipped = project_to_otio(self.original)
        path = self.folder / "elsewhere.otio"
        path.write_text(text, encoding="utf-8")
        editor = Editor(Project.new("Empty"))
        editor.import_timeline(str(path))
        self.assertEqual(sorted(s.name for s in editor.project.sources), ["broll.mp4", "music.wav", "talk.mp4"])
        self.assertTrue(all("Relink" in s.warning for s in editor.project.sources))
        self.assertTrue(any("not found" in line for line in editor.last_import_report))
        self._assert_same(_layout(editor.project), _layout(self.original))

    def test_one_undo_removes_the_new_sequence(self):
        text, _skipped = project_to_otio(self.original)
        editor, _name = self._import(text, ".otio")
        self.assertTrue(editor.can_undo)
        editor.undo()
        self.assertFalse(editor.can_undo)
        self.assertEqual(editor.project.to_dict(), self.original.to_dict())

    def test_a_second_import_gets_its_own_name(self):
        text, _skipped = project_to_otio(self.original)
        path = self.folder / "cut.otio"
        path.write_text(text, encoding="utf-8")
        editor = Editor(self.original)
        self.assertEqual(editor.import_timeline(str(path)), "cut")
        self.assertEqual(editor.import_timeline(str(path)), "cut 2")


FCPXML = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE fcpxml>
<fcpxml version="1.10">
  <resources>
    <format id="r1" frameDuration="1001/30000s" width="1920" height="1080"/>
    <asset id="r2" name="interview" start="3600s" duration="600s" hasVideo="1" hasAudio="1" format="r1">
      <media-rep kind="original-media" src="file:///C:/cutroom-missing/interview.mov"/>
    </asset>
    <asset id="r3" name="song" start="0s" duration="300s" hasAudio="1" src="music/song.wav"/>
    <effect id="r4" name="Gaussian Blur" uid="FFGaussianBlur"/>
  </resources>
  <library>
    <event name="Day 1">
      <project name="Talk">
        <sequence format="r1" tcStart="3600s" duration="10s">
          <spine>
            <asset-clip ref="r2" offset="3600s" start="3610s" duration="5s" name="interview">
              <asset-clip ref="r3" lane="-1" offset="3611s" start="0s" duration="4s" name="song"/>
              <filter-video ref="r4" name="Gaussian Blur"/>
              <marker start="3612s" duration="1001/30000s" value="Look here" note="a note"/>
            </asset-clip>
            <gap offset="3605s" start="0s" duration="2s" name="Gap"/>
            <asset-clip ref="r2" offset="3607s" start="3700s" duration="3003/1000s" name="interview"/>
          </spine>
        </sequence>
      </project>
    </event>
  </library>
</fcpxml>
"""

EDL = """TITLE: Hand made
FCM: DROP FRAME

001  INTERVIE V     C        00:00:10;00 00:00:15;00 01:00:00;00 01:00:05;00
* FROM CLIP NAME: interview.mov

002  INTERVIE V     C        00:00:15;00 00:00:15;00 01:00:05;00 01:00:05;00
002  BROLL    V     D    030 00:00:02;00 00:00:07;00 01:00:05;00 01:00:10;00
* FROM CLIP NAME: broll.mp4

003  BROLL    V     C        00:00:20;00 00:00:25;00 01:00:10;00 01:00:12;15
M2   BROLL       059.9       00:00:20;00
* FROM CLIP NAME: broll.mp4

004  MUSIC    A     C        00:00:00;00 00:00:12;00 01:00:00;00 01:00:12;00
* FROM CLIP NAME: song.wav
"""


class HandWrittenTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="cutroom-interchange-"))
        self.addCleanup(shutil.rmtree, self.folder, ignore_errors=True)

    def test_fcpxml_rational_times_gap_offsets_and_connected_clip(self):
        path = self.folder / "talk.fcpxml"
        path.write_text(FCPXML, encoding="utf-8")
        timeline = ii.read_timeline(path)
        self.assertEqual(timeline.rate, ii.Fraction(30000, 1001))
        self.assertEqual((timeline.width, timeline.height), (1920, 1080))
        video = [t for t in timeline.tracks if t.kind == "Video"][0].clips
        self.assertEqual([(c.start, c.source_in, c.duration) for c in video],
                         [(0, 10, 5), (7, 100, ii.Fraction(3003, 1000))])
        self.assertTrue(all(c.sound for c in video))
        audio = [t for t in timeline.tracks if t.kind == "Audio"][0].clips
        self.assertEqual([(c.start, c.source_in, c.duration) for c in audio], [(1, 0, 4)])
        self.assertEqual(os.path.normcase(audio[0].media), os.path.normcase(str(self.folder / "music" / "song.wav")))
        self.assertEqual([(m.start, m.name, m.comment) for m in timeline.markers], [(2, "Look here", "a note")])
        self.assertIn("Gaussian Blur on clip 1", " ".join(timeline.report()))

        editor = Editor(Project.new("Doc"))
        name = editor.import_timeline(str(path))
        project = editor.project
        self.assertEqual((name, project.fps, project.width), ("talk", "30000/1001", 1920))
        starts = sorted((c.start_ms, c.in_ms, c.duration_ms) for c in project.clips
                        if project.track(c.track_id).kind == "Video")
        self.assertEqual(starts, [(0, 10000, 5000), (7000, 100000, 3003)])
        self.assertIn("1 effect was left out: Gaussian Blur on clip 1 (interview).", editor.last_import_report)

    def test_fcpxml_bundle_folder(self):
        bundle = self.folder / "talk.fcpxmld"
        bundle.mkdir()
        (bundle / "Info.fcpxml").write_text(FCPXML, encoding="utf-8")
        timeline = ii.read_timeline(bundle)
        self.assertEqual(len(timeline.clips), 3)

    def test_edl_drop_frame_dissolve_m2_and_media_folder(self):
        media = self.folder / "media"
        (media / "sub").mkdir(parents=True)
        for name in ("interview.mov", "broll.mp4", "song.wav"):
            (media / "sub" / name).write_bytes(b"")
        path = self.folder / "hand.edl"
        path.write_text(EDL, encoding="utf-8")
        timeline = ii.read_timeline(path, media)
        self.assertEqual(timeline.rate, ii.Fraction(30000, 1001))
        video = [t for t in timeline.tracks if t.kind == "Video"][0]
        self.assertEqual(len(video.clips), 3)
        self.assertEqual(os.path.normcase(video.clips[0].media), os.path.normcase(str(media / "sub" / "interview.mov")))
        self.assertAlmostEqual(float(video.clips[0].start), 0, places=6)
        self.assertAlmostEqual(float(video.clips[1].start), 5.005, places=3)
        self.assertAlmostEqual(video.clips[2].speed, 59.9 / (30000 / 1001), places=4)
        self.assertEqual(len(video.dissolves), 1)
        self.assertAlmostEqual(float(video.dissolves[0][1]), 1.001, places=3)
        self.assertIn("The record timecode starts at 01:00:00:00; the sequence starts at 0.", timeline.report())

        def probe(file_path):  # The window's probe: here every file is a long video with sound, or a song.
            kind = "Audio" if file_path.endswith(".wav") else "Video"
            return Source("probe", file_path, Path(file_path).name, kind, 600000, kind == "Video", True,
                          1920 if kind == "Video" else 0, 1080 if kind == "Video" else 0)

        editor = Editor(Project.new("Doc"))
        editor.media_probe = probe
        editor.import_timeline(str(path), str(media))
        project = editor.project
        self.assertEqual(project.fps, "30000/1001")
        v1 = sorted((c for c in project.clips if project.track(c.track_id).kind == "Video"), key=lambda c: c.start_ms)
        self.assertEqual(len(v1), 3)
        # Cutroom's cross dissolve: the incoming clip moves to the track above, starting at the cut, fading in.
        self.assertTrue(v1[1].effects, "the dissolve became a cross dissolve on the incoming clip")
        self.assertNotEqual(v1[1].track_id, "v1")
        self.assertEqual(v1[0].duration_ms, 5005 + 1001)
        self.assertFalse(any("straight cut" in line for line in editor.last_import_report))
        self.assertAlmostEqual(v1[2].speed, 2.0, places=2)
        self.assertEqual(len([c for c in project.clips if project.track(c.track_id).kind == "Audio"]), 1)
        self.assertTrue(all(not s.warning for s in project.sources))

    def test_auto_editor_v3(self):
        data = {"version": "3", "timebase": "30/1", "resolution": [1280, 720],
                "v": [[{"src": "clip.mp4", "start": 0, "dur": 90, "offset": 30, "speed": 1.0}]],
                "a": [[{"src": "clip.mp4", "start": 0, "dur": 90, "offset": 30, "speed": 1.0}]]}
        path = self.folder / "cut.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        editor = Editor(Project.new("Doc"))
        editor.import_timeline(str(path))
        project = editor.project
        self.assertEqual((project.width, project.height), (1280, 720))
        self.assertEqual([(c.start_ms, c.in_ms, c.duration_ms, c.sound) for c in project.clips],
                         [(0, 1000, 3000, True)])
        self.assertTrue(any("could not be checked" in line for line in editor.last_import_report))


class HostileFileTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="cutroom-interchange-"))
        self.addCleanup(shutil.rmtree, self.folder, ignore_errors=True)

    def _refused(self, name, content, words):
        path = self.folder / name
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(content, encoding="utf-8")
        with self.assertRaises(ii.InterchangeError) as caught:
            ii.read_timeline(path)
        self.assertIn(words, str(caught.exception))
        return str(caught.exception)

    def test_doctype_with_an_entity_is_refused(self):
        self._refused("bomb.xml", '<?xml version="1.0"?>\n<!DOCTYPE xmeml [<!ENTITY a "aaaaaaaa">]>\n'
                                  "<xmeml><sequence><name>&a;</name></sequence></xmeml>", "entities")
        self._refused("ext.fcpxml", '<?xml version="1.0"?>\n<!DOCTYPE fcpxml SYSTEM "http://x/y.dtd">\n<fcpxml/>',
                      "document type")

    def test_a_60_mb_file_is_refused_before_reading(self):
        path = self.folder / "huge.otio"
        with open(path, "wb") as handle:
            handle.truncate(60 * 1024 * 1024)
        with self.assertRaises(ii.InterchangeError) as caught:
            ii.read_timeline(path)
        self.assertIn("up to 50 MB", str(caught.exception))

    def test_negative_durations_and_nan_are_refused(self):
        clip = {"OTIO_SCHEMA": "Clip.1", "name": "bad", "source_range": {
            "OTIO_SCHEMA": "TimeRange.1", "start_time": {"OTIO_SCHEMA": "RationalTime.1", "rate": 30, "value": 0},
            "duration": {"OTIO_SCHEMA": "RationalTime.1", "rate": 30, "value": -30}},
            "media_reference": {"OTIO_SCHEMA": "MissingReference.1", "name": "x"}}
        timeline = {"OTIO_SCHEMA": "Timeline.1", "name": "t", "tracks": {
            "OTIO_SCHEMA": "Stack.1", "children": [{"OTIO_SCHEMA": "Track.1", "kind": "Video", "children": [clip]}]}}
        self._refused("negative.otio", json.dumps(timeline), "negative")
        self._refused("nan.otio", '{"OTIO_SCHEMA": "Timeline.1", "value": NaN}', "not a real time")
        self._refused("negative.fcpxml", FCPXML.replace('duration="5s" name="interview"',
                                                         'duration="-5s" name="interview"'), "negative")

    def test_deep_nesting_is_refused(self):
        self._refused("deep.otio", "[" * 200 + "]" * 200, "nested")
        self._refused("deeper.otio", "[" * 100000 + "]" * 100000, "nested")
        self._refused("deep.xml", "<xmeml>" + "<a>" * 100 + "</a>" * 100 + "</xmeml>", "nested")

    def test_report_lists_a_left_out_effect(self):
        editor = _project(self.folder)
        data = json.loads(project_to_otio(editor.project)[0])
        first = data["tracks"]["children"][0]["children"][0]
        first["effects"].append({"OTIO_SCHEMA": "Effect.1", "name": "", "effect_name": "Gaussian Blur",
                                 "metadata": {}})
        path = self.folder / "blur.otio"
        path.write_text(json.dumps(data), encoding="utf-8")
        target = Editor(editor.project)
        target.import_timeline(str(path))
        self.assertIn("1 effect was left out: Gaussian Blur on clip 1 (talk.mp4).", target.last_import_report)

    def test_unknown_suffix_and_unrelated_xml(self):
        self._refused("notes.txt", "hello", "Cutroom imports timelines")
        self._refused("page.xml", "<html/>", "neither Final Cut Pro 7 XML")

    def test_aaf_without_pyaaf2_says_so(self):
        if ii.aaf_available():
            self.skipTest("pyaaf2 is installed here")
        path = self.folder / "cut.aaf"
        path.write_bytes(b"\0" * 64)
        with self.assertRaises(ii.InterchangeError) as caught:
            ii.read_timeline(path)
        self.assertIn("AAF needs the optional pyaaf2 package", str(caught.exception))

    @unittest.skipUnless(ii.aaf_available(), "AAF needs the optional pyaaf2 package (not installed)")
    def test_aaf_reads_with_pyaaf2(self):
        self.fail("Write an AAF round trip once pyaaf2 is installed.")


if __name__ == "__main__":
    unittest.main()
