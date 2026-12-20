"""WebVTT files as published (NASA's captions, golden-projects check B15): cue settings, identifiers, NOTE /
STYLE / REGION blocks, empty cues and character references. The text is written here; no golden file is read."""

from __future__ import annotations

import unittest

from subtitles import parse_sidecar, vtt_plain


NASA_STYLE = (
    "WEBVTT\r\n\r\n"
    "00:00:00.000 --> 00:00:00.000\r\n\r\n\r\n"           # An empty cue: left out.
    "00:00:03.146 --> 00:00:07.056 A:middle\r\n"
    "&gt;&gt; I enjoy working daily with\r\npeople and solving problems\r\n\r\n"
    "00:00:07.176 --> 00:00:10.316 A:middle\r\n"
    "and&nbsp;implementing solutions\r\n\r\n"
)

FULL = """WEBVTT - Lesson one
Kind: captions
Language: en

STYLE
::cue { color: lime }

REGION
id:bottom width:40%

NOTE This file was checked by hand.
It has two lines of notes.

intro
00:00:01.000 --> 00:00:04.000 align:start position:10% line:90%
<v Ayesha>Welcome to the <b>first</b> lesson.</v>

2
00:00:04.000 --> 00:00:05.500 region:bottom
&lt;music&gt; &amp; birds

NOTE
00:00:05.500 --> 00:00:06.000

00:00:06.000 --> 00:00:07.000
<i></i>

00:07.000 --> 00:09.000 vertical:rl
Short times work too.
"""


class WebVttTests(unittest.TestCase):
    def test_nasa_cue_settings_empty_cues_and_entities(self) -> None:
        self.assertEqual(parse_sidecar(NASA_STYLE), [
            (3146, 7056, ">> I enjoy working daily with people and solving problems"),
            (7176, 10316, "and implementing solutions"),
        ])

    def test_identifiers_blocks_and_settings(self) -> None:
        self.assertEqual(parse_sidecar(FULL, "vtt"), [
            (1000, 4000, "Ayesha: Welcome to the first lesson."),
            (4000, 5500, "<music> & birds"),
            (7000, 9000, "Short times work too."),  # Nothing from the NOTE; the tag-only cue is empty.
        ])

    def test_entities_unescape_once_and_marks_are_dropped(self) -> None:
        self.assertEqual(vtt_plain("a &amp;lt; b"), "a &lt; b")
        self.assertEqual(vtt_plain("سلام&rlm; &lrm;x"), "سلام x")

    def test_still_refused(self) -> None:
        for bad in ("WEBVTT\n\n00:00:00.000 --> 00:00:00.000\n\n",           # Only empty cues.
                    "WEBVTT\n\n00:00:04.000 --> 00:00:03.000 align:start\nbackwards\n",
                    "WEBVTT\n\nNOTE only a note\n",
                    "NOT VTT\n\n00:00:01.000 --> 00:00:02.000\nx\n"):
            with self.subTest(bad=bad[:30]), self.assertRaises(ValueError):
                parse_sidecar(bad, "vtt")


if __name__ == "__main__":
    unittest.main()
