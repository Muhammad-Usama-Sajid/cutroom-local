"""The Watch pass (plan v2 Phase C, "Render audit (the 'Watch' pass)"; R21): Cutroom watches its own export.

Short synthetic exports made here: a frozen stretch, a stray frame and a one-frame flash at cuts, a low-contrast and a
too-fast caption, a cut through a tone "word"; Whisper (test_media/models/ggml-base.bin) hears a word cut in half,
skipped with the reason when the model is not there. No network.
"""

import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import time
import unittest
from unittest import mock
import wave

import numpy as np

import export_audit
from effects import Graphic
from media_engine import RenderCancelled, discover_tools
from project import Editor, Project, Source
import watch_pass

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
STARTER = export_audit.audit_rules()
MODEL = Path(os.environ.get("CUTROOM_WHISPER_MODEL") or
             Path(__file__).resolve().parent.parent / "test_media" / "models" / "ggml-base.bin")
SIZE = "320x180"


def ffmpeg(*arguments) -> None:
    tool, _probe = discover_tools()
    subprocess.run([tool, "-hide_banner", "-v", "error", "-y", *arguments], check=True, capture_output=True,
                   timeout=180, creationflags=NO_WINDOW)


def encode(path: Path, *arguments) -> Path:
    ffmpeg(*arguments, "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-r", "30", str(path))
    return path


def shots_export(path: Path) -> Path:
    """Four shots at 30 fps, cuts on the timeline at 1000, 2000 and 3000 ms: clean at 1000; the second shot runs
    ONE frame past the cut at 2000 (a stray frame); a single white frame flashes at 3000."""
    sources = [f"testsrc2=s={SIZE}:r=30:d=2", f"smptebars=s={SIZE}:r=30:d=2", f"rgbtestsrc=s={SIZE}:r=30:d=2",
               f"color=c=white:s={SIZE}:r=30:d=1", f"color=c=0x2040a0:s={SIZE}:r=30:d=2"]
    frames = [30, 31, 29, 1, 29]
    inputs = [part for source in sources for part in ("-f", "lavfi", "-i", source)]
    chains = ";".join(f"[{index}:v]trim=end_frame={count},setpts=PTS-STARTPTS,format=yuv420p,setsar=1[s{index}]"
                      for index, count in enumerate(frames))
    joined = "".join(f"[s{index}]" for index in range(len(frames)))
    return encode(path, *inputs, "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-filter_complex",
                  f"{chains};{joined}concat=n={len(frames)}:v=1:a=0[v]", "-map", "[v]", "-map", f"{len(frames)}:a",
                  "-c:a", "aac", "-shortest")


def facts(duration_ms: int, *, cuts=(), sound_cuts=(), motion=(), captions=(), codec="h264") -> dict:
    return {"codec": codec, "quality": "High", "picture_spans": [[0, duration_ms]], "offset_ms": 0,
            "duration_ms": duration_ms,
            "watch": {"fps": 30.0, "size": [320, 180], "cuts": list(cuts), "sound_cuts": list(sound_cuts),
                      "motion": [list(span) for span in motion], "captions": list(captions)}}


def ids(found) -> list[str]:
    return [item["id"] for item in found]


class Folder(unittest.TestCase):
    def setUp(self):
        self._folder = tempfile.TemporaryDirectory(prefix="cutroom-watch-")
        self.root = Path(self._folder.name)

    def tearDown(self):
        self._folder.cleanup()


class PictureTests(Folder):
    def test_a_frozen_stretch_is_found_where_the_clip_moves_and_not_where_its_media_stands_still(self):
        source = encode(self.root / "talk.mp4", "-f", "lavfi", "-i", f"testsrc2=s={SIZE}:r=30:d=4")
        frozen = encode(self.root / "frozen.mp4", "-f", "lavfi", "-i", f"testsrc2=s={SIZE}:r=30:d=4",
                        "-filter_complex", "[0:v]split[a][b];[a][b]freezeframes=first=30:last=74:replace=30[v]",
                        "-map", "[v]")
        moving = [[0, 4000, str(source), 0, 1.0, "talk"]]
        result = watch_pass.run(frozen, facts(4000, motion=moving), STARTER, speech=False)
        (finding,) = result["found"]
        self.assertTrue(finding["id"].startswith("frozen:"), finding)
        self.assertLessEqual(abs(finding["at_ms"] - 1000), 70, finding)
        self.assertIn("stands still for 1.5 s", finding["text"])
        self.assertIn("talk", finding["text"])
        self.assertTrue(finding["fix"])
        self.assertFalse(finding["repair"], "Warn only")
        # The media itself stands still there (a paused screen): nothing is wrong.
        still = [[0, 4000, str(frozen), 0, 1.0, "screen"]]
        self.assertEqual(watch_pass.run(frozen, facts(4000, motion=still), STARTER, speech=False)["found"], [])
        # A still picture on the timeline there (no moving clip): not a finding either.
        self.assertEqual(watch_pass.run(frozen, facts(4000), STARTER, speech=False)["found"], [])
        # A moving export is never frozen.
        self.assertEqual(watch_pass.run(source, facts(4000, motion=moving), STARTER, speech=False)["found"], [])

    def test_a_stray_frame_and_a_flash_frame_at_cuts_and_the_frame_strip(self):
        path = shots_export(self.root / "shots.mp4")
        result = watch_pass.run(path, facts(4000, cuts=(1000, 2000, 3000)), STARTER, speech=False)
        found = {item["id"]: item for item in result["found"]}
        self.assertEqual(sorted(found), ["flash:3000", "stray:2000"], result)
        self.assertIn("1 frame of the outgoing shot shows after the cut at 0:02", found["stray:2000"]["text"])
        self.assertIn("Trim 1 frame", found["stray:2000"]["fix"])
        self.assertIn("flashes", found["flash:3000"]["text"])
        self.assertEqual(found["flash:3000"]["at_ms"], 3000)
        self.assertEqual(result["checked"]["cuts"], 3)
        # The frame strip: the frame before and after each cut, small JPEGs in "<export>.audit".
        folder = self.root / "shots.audit"
        self.assertEqual(result["folder"], str(folder))
        self.assertEqual([item["cut_ms"] for item in result["strip"]], [1000, 2000, 3000])
        for item in result["strip"]:
            for side in ("before", "after"):
                picture = Path(item[side])
                self.assertEqual(picture.parent, folder)
                self.assertEqual(picture.read_bytes()[:2], b"\xff\xd8", "A JPEG")
                self.assertLess(picture.stat().st_size, 40_000, "Small")
        self.assertEqual(len(list(folder.glob("cut-*.jpg"))), 6)

    def test_judge_cut_reads_the_changes_between_frames(self):
        a, b, white = np.zeros((36, 64), np.float32), np.full((36, 64), 120, np.float32), \
            np.full((36, 64), 255, np.float32)
        self.assertIsNone(watch_pass.judge_cut([a, a, a, b, b, b], 3, True), "Clean")
        self.assertEqual(watch_pass.judge_cut([a, a, a, a, b, b], 3, True), ("stray", 1))
        self.assertEqual(watch_pass.judge_cut([a, a, a, white, b, b], 3, True), ("flash", 3))
        self.assertIsNone(watch_pass.judge_cut([a, a, a, a, a, a], 3, True), "A jump cut with no visible change")
        self.assertIsNone(watch_pass.judge_cut([a, a, b, b, b, b], 3, False), "One frame early off the frame grid")


class CaptionTests(Folder):
    def test_a_low_contrast_caption_and_a_caption_too_fast_to_read(self):
        bars = ",".join(f"drawbox=x={x}:y=134:w=40:h=22:color={colour}:t=fill:enable='{when}'"
                        for colour, when in (("0xFFFF99", "lt(t,1)"), ("0x000080", "gte(t,1)"))
                        for x in (50, 120, 190))
        path = encode(self.root / "captions.mp4", "-f", "lavfi", "-i", f"color=c=0xF4F4F4:s={SIZE}:r=30:d=2",
                      "-vf", bars)
        box = [40 / 320, 130 / 180, 240 / 320, 30 / 180]
        captions = [
            {"id": "pale", "start": 0, "end": 1000, "text": "Patience is light, and gratitude opens every door",
             "color": "#ffff99", "background": "", "stroke_color": "#000000", "stroke_width": 0.0,
             "shadow": False, "box": box},
            {"id": "outlined", "start": 0, "end": 1000, "text": "Patience", "color": "#ffff99", "background": "",
             "stroke_color": "#000000", "stroke_width": 4.0, "shadow": False, "box": box},
            {"id": "boxed", "start": 0, "end": 1000, "text": "Patience", "color": "#ffff99",
             "background": "#ff202020", "stroke_color": "#000000", "stroke_width": 0.0, "shadow": False, "box": box},
            {"id": "navy", "start": 1000, "end": 2000, "text": "Gratitude", "color": "#000080", "background": "",
             "stroke_color": "#000000", "stroke_width": 0.0, "shadow": False, "box": box}]
        result = watch_pass.run(path, facts(2000, captions=captions), STARTER, speech=False)
        found = {item["id"]: item for item in result["found"]}
        self.assertEqual(sorted(found), ["contrast:pale", "cps:pale"], result)
        self.assertIn("hard to read", found["contrast:pale"]["text"])
        self.assertIn("dark text colour", found["contrast:pale"]["fix"])
        self.assertIn("49 characters a second", found["cps:pale"]["text"])
        self.assertIn("at least 2.9 s", found["cps:pale"]["fix"])
        self.assertEqual(result["checked"]["captions"], 4)
        # The owner's reading-speed rule switched off: no length check.
        rules = export_audit.audit_rules()
        next(rule for rule in rules if rule.action.get("check") == "caption_reading_speed").status = "off"
        self.assertEqual(ids(watch_pass.run(path, facts(2000, captions=captions[:1]), rules, speech=False)["found"]),
                         ["contrast:pale"])

    def test_one_caption_speed_rule_with_the_captions_cutroom_makes(self):
        """Question 57 (14 November 2026): the Watch pass uses subtitles.too_fast - each script's own limit, base
        letters only in Urdu / Arabic - not its own 17 characters a second; the owner's own number still wins."""
        import rules_engine
        # 31 base letters and spaces, 53 characters with the harakat: 15.5 a second, not 26.5.
        harakat = "بِسْمِ اللّٰهِ الرَّحْمٰنِ " * 2
        captions = [{"id": "english18", "start": 0, "end": 2000, "text": "c" * 36},
                    {"id": "english21", "start": 2000, "end": 4000, "text": "d" * 42},
                    {"id": "urdu", "start": 4000, "end": 6000, "text": harakat},
                    {"id": "hindi21", "start": 6000, "end": 8000, "text": "क" * 42}]
        found = watch_pass._caption_lengths({"captions": captions}, STARTER, export_audit)
        self.assertEqual(ids(found), ["cps:english21"], found)
        self.assertIn("at most 20", found[0]["text"])
        self.assertIn("at least 2.5 s", found[0]["fix"], "42 letters at the comfortable 17 a second")
        rule = next(rule for rule in rules_engine.STARTER if rule["action"]["check"] == "caption_reading_speed")
        own = rules_engine.Rule.from_dict({**rule, "action": {**rule["action"], "max_cps": 15.0}, "version": 2})
        found = watch_pass._caption_lengths({"captions": captions[:1]}, [own], export_audit)
        self.assertEqual(ids(found), ["cps:english18"], "The owner's own 15 a second")

    def test_colours_and_the_contrast_ratio(self):
        self.assertEqual(watch_pass.colour("#fff"), (255, 255, 255, 1.0))
        self.assertEqual(watch_pass.colour("#80102030")[:3], (16, 32, 48))
        self.assertAlmostEqual(watch_pass.colour("#80102030")[3], 128 / 255)
        self.assertIsNone(watch_pass.colour("not a colour"))
        self.assertAlmostEqual(watch_pass.contrast_ratio((0, 0, 0), (255, 255, 255)), 21.0, places=2)
        self.assertAlmostEqual(watch_pass.contrast_ratio((119, 119, 119), (255, 255, 255)), 4.48, places=2)


class SoundTests(Folder):
    def tone_export(self) -> Path:
        """A grey picture and three tone "words": one cut off at full strength at 1.0 s, one that starts at full
        strength at 2.5 s, and one that fades out by itself before the cut at 3.5 s."""
        expression = ("0.4*sin(2*PI*440*t)*(gte(t,0.5)*lt(t,1.0)+gte(t,2.5)*lt(t,3.2)"
                      "+gte(t,3.25)*lt(t,3.4)*min(1,(3.4-t)/0.05))")
        return encode(self.root / "tone.mp4", "-f", "lavfi", "-i", f"color=c=gray:s={SIZE}:r=30:d=4",
                      "-f", "lavfi", "-i", f"aevalsrc=exprs='{expression}':s=48000:d=4", "-map", "0:v", "-map",
                      "1:a", "-c:a", "aac", "-b:a", "192k", "-shortest")

    def test_a_cut_through_a_tone_word_is_found_from_the_sound_alone(self):
        path = self.tone_export()
        result = watch_pass.run(path, facts(4000, sound_cuts=(1000, 2000, 2500, 3500)), STARTER, speech=False)
        found = {item["id"]: item for item in result["found"]}
        self.assertEqual(sorted(found), ["clipped:1000", "clipped:2500"], result)
        self.assertIn("stops at full strength at the cut at 0:01", found["clipped:1000"]["text"])
        self.assertIn("starts at full strength", found["clipped:2500"]["text"])
        self.assertIn("pause", found["clipped:1000"]["fix"])
        self.assertEqual(result["checked"]["sound_cuts"], 4)
        self.assertEqual(result["checked"]["listened"], 0, "Not listened to: speech=False")

    def test_judge_sound_on_plain_samples(self):
        rate, half = watch_pass.RATE, watch_pass.HALF_MS
        t = np.arange(2 * half * rate // 1000) / rate
        tone = (0.4 * 32767 * np.sin(2 * np.pi * 300 * t)).astype(np.int16)
        cut = half * rate // 1000
        stopped = tone.copy()
        stopped[cut:] = 0
        stopped[: cut - rate // 2] = 0
        self.assertTrue(watch_pass.judge_sound(stopped)["hard_stop"])
        quiet = np.zeros_like(tone)
        quiet[: cut - rate // 2] = tone[: cut - rate // 2]
        self.assertFalse(watch_pass.judge_sound(quiet)["suspect"], "Quiet at the cut: no word can be cut")
        running = tone.copy()
        running[: rate // 2] = 0
        verdict = watch_pass.judge_sound(running)
        self.assertEqual((verdict["through"], verdict["hard_stop"], verdict["hard_start"]), (True, False, False))
        self.assertFalse(watch_pass.judge_sound(tone)["suspect"], "A steady sound with no quiet: no evidence")

    def test_word_at_cut(self):
        words = [[100, 600, "Welcome"], [700, 1450, "patience,"], [1700, 2300, "and"]]
        self.assertEqual(watch_pass.word_at_cut(words, 1500), [700, 1450, "patience"])
        self.assertEqual(watch_pass.word_at_cut(words, 1620), [1700, 2300, "and"], "Starts within reach")
        self.assertIsNone(watch_pass.word_at_cut(words[:2], 1650), "Nothing within reach")
        self.assertEqual(watch_pass.word_at_cut([[1400, 1650, "cut"]], 1500), [1400, 1650, "cut"])
        # Sound running on through the cut: only a word across the cut counts, not one ending just before it.
        self.assertIsNone(watch_pass.word_at_cut(words, 1500, reach=-watch_pass.WORD_INSIDE_MS))
        self.assertEqual(watch_pass.word_at_cut([[1400, 1650, "cut"]], 1500, reach=-60), [1400, 1650, "cut"])


@unittest.skipUnless(MODEL.is_file(), f"The offline speech model is not at {MODEL} (set CUTROOM_WHISPER_MODEL).")
class WhisperTests(Folder):
    def flite(self, text: str) -> np.ndarray:
        target = self.root / f"say-{abs(hash(text))}.wav"
        ffmpeg("-f", "lavfi", "-i", f"flite=text='{text}':voice=slt", "-ar", "16000", "-ac", "1", str(target))
        with wave.open(str(target)) as handle:
            return np.frombuffer(handle.readframes(handle.getnframes()), dtype=np.int16)

    def test_whisper_hears_a_word_cut_in_half_and_a_cut_in_a_pause_is_clean(self):
        import transcription
        if not transcription.has_whisper_filter():
            self.skipTest("This FFmpeg has no whisper filter.")
        tool, _probe = discover_tools()
        listed = subprocess.run([tool, "-hide_banner", "-filters"], capture_output=True, text=True, timeout=60,
                                creationflags=NO_WINDOW).stdout
        if " flite " not in listed:
            self.skipTest("This FFmpeg has no flite voice to make the speech.")
        first = self.flite("Today we talk about patience")
        second = self.flite("and gratitude for every lesson")
        third = self.flite("peace be upon you")
        blocks = first[: len(first) // 320 * 320].astype(np.float64).reshape(-1, 320)
        energy = np.sqrt(np.mean(blocks * blocks, axis=1))
        loud = np.flatnonzero(energy >= energy.max() / 2)
        cut_at = int(loud[-1]) * 320 + 160  # In the middle of the last loud 20 ms: inside "patience"
        silence = np.zeros(16 * 700, np.int16)
        sound = np.concatenate([first[:cut_at], second, silence, third, silence])
        first_cut = cut_at // 16
        second_cut = (cut_at + len(second) + len(silence) // 2) // 16
        wav = self.root / "speech.wav"
        with wave.open(str(wav), "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(2)
            handle.setframerate(16000)
            handle.writeframes(sound.tobytes())
        seconds = len(sound) / 16000
        path = encode(self.root / "speech.mp4", "-f", "lavfi", "-i", f"color=c=gray:s={SIZE}:r=30:d={seconds:.3f}",
                      "-i", str(wav), "-map", "0:v", "-map", "1:a", "-c:a", "aac", "-b:a", "192k", "-shortest")
        with mock.patch.object(watch_pass, "MIN_BUDGET_S", 180.0):  # A cold model load can take 20 s or more.
            result = watch_pass.run(path, facts(int(seconds * 1000), sound_cuts=(first_cut, second_cut)), STARTER,
                                    speech=MODEL, language="en")
        found = {item["id"]: item for item in result["found"]}
        self.assertEqual(sorted(found), [f"clipped:{first_cut}"], result)
        self.assertIn("The word \"", found[f"clipped:{first_cut}"]["text"], "Whisper names the word")
        self.assertEqual(result["checked"]["listened"], 1, "Whisper only listens where the sound is loud at the cut")


class AuditTests(Folder):
    def test_the_watch_pass_runs_after_the_audit_its_findings_warn_and_the_record_lists_the_strip(self):
        path = shots_export(self.root / "out.mp4")
        file_facts = facts(4000, cuts=(1000, 2000, 3000))
        quiet = {"integrated_lufs": -14.0, "peak_dbfs": -3.0}
        report = export_audit.audit_file(path, file_facts, STARTER, measure=lambda _path: quiet,
                                         sample=lambda _path, _ms: 200, speech=False)
        self.assertEqual(report["status"], "warn", report)
        self.assertEqual(ids(report["left"]), ["stray:2000", "flash:3000"])
        self.assertTrue(all(item["fix"] and not item["repair"] for item in report["left"]))
        self.assertEqual(len(report["watch"]["strip"]), 3)
        self.assertLessEqual(report["watch"]["seconds"], report["watch"]["budget_s"])
        words = export_audit.summary(report)
        self.assertIn("2 problem(s) remain", words)
        self.assertIn("The frame strip of 3 cut(s) is in \"out.audit\"", words)
        log = export_audit.AuditLog(self.root / "data")
        record = log.add(export_audit.combine(None, report), project=Project.new("Bayan"), file=path, source="export")
        (stored,) = log.records()
        self.assertEqual(stored["watch"]["strip"], record["watch"]["strip"])
        self.assertEqual([item["cut_ms"] for item in stored["watch"]["strip"]], [1000, 2000, 3000])
        line = json.loads((self.root / "data" / export_audit.LOG_NAME).read_text(encoding="utf-8").splitlines()[0])
        self.assertIn("fix", line["left"][0])
        # Without the Watch pass's facts (an older caller), the audit is as before.
        plain = {key: value for key, value in file_facts.items() if key != "watch"}
        self.assertNotIn("watch", export_audit.audit_file(path, plain, STARTER, measure=lambda _path: quiet,
                                                          sample=lambda _path, _ms: 200))

    def test_a_failing_watch_pass_never_fails_the_audit_and_cancel_stops_it(self):
        path = shots_export(self.root / "out.mp4")
        quiet = {"integrated_lufs": -14.0, "peak_dbfs": -3.0}
        with mock.patch.object(watch_pass, "run", side_effect=RuntimeError("boom")):
            report = export_audit.audit_file(path, facts(4000, cuts=(1000,)), STARTER, measure=lambda _p: quiet,
                                             sample=lambda _p, _ms: 200)
        self.assertEqual(report["status"], "passed")
        self.assertIn("boom", report["watch"]["error"])
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(RenderCancelled):
            watch_pass.run(path, facts(4000, cuts=(1000, 2000)), STARTER, cancel=cancel, speech=False)

    def test_facts_for_reads_the_cuts_the_sound_cuts_the_moving_clips_and_the_captions(self):
        editor = Editor(Project.new("Watch"))
        editor.set_sequence_settings(width=1920, height=1080, fps=30)
        talk = editor.add_source(Source("talk", "C:/cutroom-fixture/talk.mp4", "talk.mp4", "Video", 60000, True,
                                        True, width=1920, height=1080, fps=30.0))
        other = editor.add_source(Source("other", "C:/cutroom-fixture/other.mp4", "other.mp4", "Video", 60000, True,
                                         True, width=1920, height=1080, fps=30.0))
        logo = editor.add_source(Source("logo", "C:/cutroom-fixture/logo.png", "logo.png", "Image", 5000, True,
                                        False, width=1920, height=1080))
        music = Source("music", "C:/cutroom-fixture/nasheed.wav", "nasheed.wav", "Audio", 60000, False, True)
        music.sound_type = "music"
        music = editor.add_source(music)
        editor.add_clip(talk, "v1", start_ms=0, in_ms=0, duration_ms=2000)
        editor.add_clip(talk, "v1", start_ms=2000, in_ms=2000, duration_ms=2000)  # A razor split: not a cut.
        editor.add_clip(other, "v1", start_ms=4000, in_ms=10000, duration_ms=2000)
        editor.add_clip(logo, "v2", start_ms=1000, in_ms=0, duration_ms=500)
        editor.add_clip(music, "a1", start_ms=500, in_ms=0, duration_ms=3000)
        track = editor.add_track("Video")
        editor.rename_track(track, "Captions")
        caption = editor.add_graphic(Graphic(kind="text", text="Sabr", x=480, y=900, width=960, height=108,
                                             color="#ffff00"), track, 2500, 1500, name="Caption")
        got = export_audit.facts_for(editor.project, {"codec": "h264"})["watch"]
        self.assertEqual(got["cuts"], [1000, 1500, 4000])
        self.assertEqual(got["sound_cuts"], [4000], "The music's edges and the razor split are not cuts")
        self.assertEqual(got["fps"], 30.0)
        covered = [span[:2] for span in got["motion"]]
        self.assertEqual(covered, [[0, 1000], [1500, 2000], [2000, 4000], [4000, 6000]], "Not under the still logo")
        media, media_at, speed = got["motion"][3][2:5]
        self.assertEqual((Path(media), media_at, speed), (Path("C:/cutroom-fixture/other.mp4"), 10000, 1.0))
        self.assertEqual(got["motion"][1][3], 1500, "The media time where the span starts")
        (entry,) = got["captions"]
        self.assertEqual((entry["id"], entry["start"], entry["end"], entry["color"]), (caption, 2500, 4000, "#ffff00"))
        self.assertEqual(entry["box"], [0.25, 900 / 1080, 0.5, 0.1])
        part = export_audit.facts_for(editor.project, {"codec": "h264", "range": "in-out"})
        self.assertEqual(part["watch"]["cuts"], [1000, 1500, 4000])
        editor.set_timeline_range(1200, 3000)
        part = export_audit.facts_for(editor.project, {"codec": "h264", "range": "in-out"})
        self.assertEqual(part["watch"]["cuts"], [1500], "Only the cuts inside the exported range")


class SpeedTests(Folder):
    def test_the_pass_takes_under_a_quarter_of_the_videos_length(self):
        sources = ["testsrc2=s=640x360:r=30:d=2", "smptebars=s=640x360:r=30:d=2"]
        inputs = [part for source in sources for part in ("-f", "lavfi", "-i", source)]
        splits = ";".join(f"[{source}:v]split=5" + "".join(f"[i{source}_{n}]" for n in range(5))
                          for source in range(2))
        chains = ";".join(f"[i{index % 2}_{index // 2}]trim=end_frame=60,setpts=PTS-STARTPTS,format=yuv420p[p{index}]"
                          for index in range(10))
        path = encode(self.root / "long.mp4", *inputs, "-filter_complex",
                      f"{splits};{chains};" + "".join(f"[p{index}]" for index in range(10)) + "concat=n=10:v=1:a=0[v]",
                      "-map", "[v]")
        cuts = [2000 * index for index in range(1, 10)]
        captions = [{"id": f"c{index}", "start": 2000 * index, "end": 2000 * index + 1800, "text": "Sabr",
                     "color": "#ffffff", "background": "", "stroke_color": "#000000", "stroke_width": 0.0,
                     "shadow": False, "box": [0.1, 0.8, 0.8, 0.12]} for index in range(10)]
        working = time.process_time()
        result = watch_pass.run(path, facts(20000, cuts=cuts, captions=captions), STARTER, speech=False)
        working = time.process_time() - working
        self.assertEqual(result["checked"]["cuts"], 9)
        self.assertEqual(result["checked"]["captions"], 10)
        self.assertEqual(result["notes"], [])
        self.assertLessEqual(result["checked"]["decoded"], result["checked"]["frames"], "Never decoded twice")
        # The work (this process's time, which other programs on the PC do not inflate) stays under a quarter of the
        # video's length; the wall time is in the record ("seconds").
        self.assertLess(working, 20 * watch_pass.BUDGET_SHARE, result)
        self.assertLessEqual(result["seconds"], result["budget_s"])


if __name__ == "__main__":
    unittest.main()
