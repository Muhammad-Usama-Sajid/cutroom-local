"""Edit like a reference (reference_match.py): the two scripts aligned word by word, a reference event's time
mapped to the owner's time, the talk tightened at its pauses (never inside the voice), and the reusable UI moments:
each moment's example makes a plan overlay_renderer accepts, English and Urdu, refusals in plain words (an unknown
parameter, an Arabic quotation), a counter that counts down, a composed moment drawn where it should be, and
graphic.insert_ui_moment placing one as a motion overlay clip in ONE undo."""

from __future__ import annotations

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

import fonts
import overlay_renderer
import reference_match as rm
from project import Editor, Project

W, H, FPS = 540, 960, 30
_SAVED = []

REF = [[0, 300, "How"], [300, 600, "can"], [600, 700, "a"], [700, 1150, "video"], [1150, 1750, "editor"],
       [1750, 2100, "make"], [2100, 2500, "money"], [2500, 2900, "without"], [2900, 3300, "wasting"]]
OWN = [[0, 1100, "How"], [1100, 1300, "can"], [1300, 1500, "a"], [1500, 2700, "video"], [2700, 4000, "editor"],
       [4000, 5000, "make"], [5000, 5800, "money"], [5800, 7100, "without"], [7100, 7500, "wasting"]]


def setUpModule():
    QApplication.instance() or QApplication([])
    _SAVED.append(fonts.state())


def tearDownModule():
    overlay_renderer.clear_frame_cache()
    rm._MEASURED.clear()
    fonts.restore(_SAVED.pop())


class ScriptAlignment(unittest.TestCase):
    def test_the_same_words_pair_up_in_order_with_spelling_slips(self):
        ref = [[0, 1, w] for w in "how can a video editor make money watching the tutorials".split()]
        own = [[0, 1, w] for w in "How can a video editor make money uh watching tutorial".split()]
        pairs = rm.align_words(ref, own)
        self.assertIn((0, 0), pairs)
        self.assertIn((6, 6), pairs)          # money
        self.assertIn((7, 8), pairs)          # watching, after the extra "uh"
        self.assertIn((9, 9), pairs)          # tutorials / tutorial
        self.assertEqual(pairs, sorted(pairs))
        self.assertTrue(all(b - a == pairs[-1][1] - pairs[-1][0] or b > a or b == a for a, b in pairs))

    def test_a_reference_time_lands_at_the_same_place_in_the_owner_word(self):
        pairs = rm.align_words(REF, OWN)
        self.assertEqual(len(pairs), len(REF))
        self.assertEqual(rm.map_time(2300, REF, OWN, pairs), 5400)   # half way through "money"
        self.assertEqual(rm.map_time(2100, REF, OWN, pairs), 5000)   # the start of "money"
        self.assertEqual(rm.map_time(3400, REF, OWN, pairs), 7600)   # after the last word: the same gap
        self.assertEqual(rm.own_word_at(5400, OWN), 6)

    def test_a_time_between_matched_words_is_shared_between_them(self):
        own = [list(w) for w in OWN]
        own[6][2] = "cash"   # "money" is not in the owner's take: the time between its neighbours is shared.
        pairs = rm.align_words(REF, own)
        self.assertNotIn(6, [a for a, _b in pairs])
        mapped = rm.map_time(2300, REF, own, pairs)
        self.assertTrue(own[5][1] < mapped < own[7][0] or own[5][1] <= mapped <= own[7][0])

    def test_no_shared_words_is_refused_in_plain_words(self):
        with self.assertRaises(rm.MomentError):
            rm.map_time(100, REF, [[0, 1, "zzz"]], [])


class Tightening(unittest.TestCase):
    def test_voice_runs_bridge_short_gaps_and_drop_clicks(self):
        quiet, loud = -55.0, -20.0
        levels = [quiet] * 10 + [loud] * 20 + [quiet] * 3 + [loud] * 10 + [quiet] * 30 + [loud] * 2 + [quiet] * 20
        runs = rm.voiced_runs(levels, window_ms=20, threshold_db=-40, bridge_ms=100, min_ms=60)
        self.assertEqual(runs, [[200, 860]])  # The 60 ms dip is inside a word; the 40 ms blip is a click.

    def test_kept_parts_have_handles_and_cuts_fall_in_pauses(self):
        runs = [[1000, 2000], [2100, 3000], [5000, 6000]]
        keep = rm.keep_ranges(runs, 8000, head_ms=100, tail_ms=150, join_ms=120)
        self.assertEqual(keep, [[900, 3150], [4900, 6150]])  # 2000-2100: too short a pause to cut.
        for start, end in runs:
            self.assertTrue(any(a <= start and end <= b for a, b in keep))
        self.assertEqual(rm.to_timeline(900, keep), 0)
        self.assertEqual(rm.to_timeline(3150, keep), 2250)
        self.assertEqual(rm.to_timeline(4000, keep), 2250)   # removed time: the next part's start
        self.assertEqual(rm.to_timeline(5000, keep), 2350)
        words = rm.timeline_words([[1000, 1400, "a"], [5000, 5500, "b"]], keep)
        self.assertEqual(words, [[100, 500, "a"], [2350, 2850, "b"]])

    def test_cuts_land_on_frames_of_a_whole_millisecond_and_parts_only_grow(self):
        keep = [[1130, 2460], [2730, 4440], [4470, 5000]]
        snapped = rm.snap_keep(keep, 30)
        self.assertEqual(snapped, [[1100, 2500], [2700, 5000]])   # 30 fps: every 3rd frame is a whole ms
        self.assertEqual(rm.whole_ms_step(30), 3)
        self.assertEqual(rm.whole_ms_step(25), 1)
        self.assertEqual(rm.snap_keep([[1010, 1990]], 25), [[1000, 2000]])
        places = rm.timeline_places(snapped, 30)
        self.assertEqual(places, [(0, 1100, 1400), (1400, 2700, 2300)])

    def test_a_retake_keeps_the_last_take_and_cuts_the_first_from_its_first_word(self):
        words = [[1200, 1400, "How"], [1400, 1750, "can"], [1750, 1920, "a"], [1920, 2570, "video?"],
                 [2570, 2810, "How"], [2810, 3150, "can"], [3150, 3240, "a"], [3240, 3790, "video"],
                 [3790, 4550, "editor"], [5060, 5990, "make"], [5990, 6500, "money"]]
        self.assertEqual(rm.find_retakes(words), [[1200, 2570, "How can a video?"]])
        once = [w for w in words if w[0] >= 2570]
        self.assertEqual(rm.find_retakes(once), [])             # nothing said twice: nothing cut
        far = words[:4] + [[w[0] + 9000, w[1] + 9000, w[2]] for w in words[4:]]
        self.assertEqual(rm.find_retakes(far), [])              # the same words much later are not a retake

    def test_a_dropped_false_start_is_left_out(self):
        keep = rm.keep_ranges([[1000, 1500], [3000, 4000]], 6000, drop=[[900, 1600]])
        self.assertEqual(len(keep), 1)
        self.assertGreater(keep[0][0], 1600)


class Moments(unittest.TestCase):
    def test_every_moment_example_makes_a_plan_the_renderer_accepts(self):
        self.assertEqual(set(rm.MOMENTS), set(rm.MOMENT_CARDS))
        for name, card in rm.MOMENT_CARDS.items():
            with self.subTest(moment=name):
                example = card["example"]
                plan = rm.moment_plan(name, W, H, FPS, example["duration_ms"], example["params"])
                checked = overlay_renderer.validate_plan(plan)
                self.assertGreater(len(checked["layers"]), 0)
                ids = [layer["id"] for layer in plan["layers"]]
                self.assertEqual(len(ids), len(set(ids)))

    def test_every_card_fills_every_field_with_use_cases_beyond_one_kind(self):
        for name, card in rm.MOMENT_CARDS.items():
            with self.subTest(moment=name):
                for key in rm.CARD_KEYS:
                    self.assertTrue(card.get(key), f"{name}: {key} is empty")
                self.assertGreaterEqual(len(card["use_cases"]), 3)
                self.assertIn("Islamic video", card["not_when"])
                self.assertEqual(card["example"]["moment"], name)

    def test_urdu_works_in_the_text_slots(self):
        plan = rm.moment_plan("link_rows", W, H, FPS, 2400, {
            "node_label": "آپ", "rows": [{"title": "قرآن کلاس", "note": "ہر جمعہ"}, {"title": "کھانا", "note": ""}]})
        overlay_renderer.validate_plan(plan)
        texts = [layer for layer in plan["layers"] if layer["kind"] == "text" and "قرآن" in layer["text"]]
        self.assertEqual(texts[0]["font"], rm.URDU)
        self.assertIn("stroke", texts[0])
        plan = rm.moment_plan("day_grid", W, H, FPS, 3000, {"title": "رمضان", "digits": "urdu", "filled": 5})
        self.assertTrue(any(layer.get("text") == "۵/۳۰" for layer in plan["layers"]))

    def test_several_key_words_make_two_serif_lines_under_the_caption(self):
        card = {"start_ms": 0, "end_ms": 1500, "words": [["just", 0], ["don't", 200], ["give", 500], ["up", 700]],
                "key": [1, 2, 3]}
        plan = rm.moment_plan("word_captions", W, H, FPS, 1500, {"cards": [card], "y": 0.5})
        keys = {layer["id"]: layer for layer in plan["layers"] if "-key" in layer["id"]}
        self.assertEqual([keys[k]["text"] for k in sorted(keys)], ["don't", "give up"])
        self.assertTrue(all(layer["font"] == rm.SERIF and "stroke" in layer for layer in keys.values()))
        first, second = (keys[k]["transform"]["y"][-1]["v"] for k in sorted(keys))
        self.assertGreater(second, first)
        self.assertGreater(first, 0.5 * H)                       # under the sans line
        with self.assertRaises(rm.MomentError):
            rm.moment_plan("word_captions", W, H, FPS, 1500, {"cards": [{**card, "key": [3, 1]}]})

    def test_refusals_are_plain_words(self):
        with self.assertRaisesRegex(rm.MomentError, "takes no colour"):
            rm.moment_plan("inverted_word", W, H, FPS, 500, {"colour": "#ffffff"})
        with self.assertRaisesRegex(rm.MomentError, "Arabic quotation"):
            rm.moment_plan("notice_stack", W, H, FPS, 2000, {"rows": [{"name": "A", "text": "إِنَّمَا الْأَعْمَالُ بِالنِّيَّاتِ"}]})
        with self.assertRaisesRegex(rm.MomentError, "Choose a moment"):
            rm.moment_plan("confetti", W, H, FPS, 500, {})

    def test_a_word_moment_reads_word_as_its_text(self):
        # The review of 1 Dec 2026 asked inverted_word with {"word": "BUT"}; it was refused ("takes no word") and a
        # review round was lost.
        self.assertEqual(rm.moment_args("inverted_word", {"word": "BUT"})["text"], "BUT")
        self.assertEqual(rm.moment_args("inverted_word", {"words": "BUT"})["text"], "BUT")
        with self.assertRaisesRegex(rm.MomentError, "takes no word"):  # Both given: the model meant two things.
            rm.moment_args("inverted_word", {"word": "BUT", "text": "AND"})

    def test_a_number_counts_down_when_it_ends_lower(self):
        values = rm.count_values(10, 0, 6, suffix=" days")
        self.assertEqual(values[0], "10 days")
        self.assertEqual(values[-1], "0 days")
        numbers = [int(v.split()[0]) for v in values]
        self.assertEqual(numbers, sorted(numbers, reverse=True))
        self.assertEqual(rm.number_text(1500, prefix="$"), "$1,500")
        self.assertEqual(rm.number_text(5, digits="urdu", suffix="/۵"), "۵/۵")

    def test_the_composed_ring_draws_round_the_head_and_turns_red(self):
        params = {"from": 0, "to": 5, "suffix": "/5", "ring": 1.0, "warn_ms": 1500, "count_ms": 800,
                  "x": 0.5, "y": 0.3, "size": 0.7}
        plan = rm.moment_plan("value_ring", W, H, FPS, 2400, params)
        early = overlay_renderer.render_frame(plan, 1200)
        late = overlay_renderer.render_frame(plan, 2000)
        r = 0.7 * W / 2
        cx, cy = 0.5 * W, 0.3 * H
        ring_left = early[int(cy) - 3:int(cy) + 4, int(cx - r) - 4:int(cx - r) + 5]
        self.assertTrue((ring_left[..., 3] > 0).any())          # The ring is drawn at its radius...
        self.assertTrue((early[int(cy) - 4:int(cy) + 5, int(cx) - 4:int(cx) + 5, 3] > 0).any())  # ...the number
        red = late[..., 0].astype(int) - late[..., 2].astype(int)
        self.assertGreater(int(((red > 80) & (late[..., 3] > 60)).sum()), 50)  # After warn_ms it is red.
        white = early[..., :3].min(axis=2)
        self.assertGreater(int(((white > 200) & (early[..., 3] > 200)).sum()), 50)


class KeyedVideoAndColour(unittest.TestCase):
    def test_a_clip_on_black_is_keyed_once_into_a_video_with_transparency_and_catalogued(self):
        import subprocess
        import tempfile
        from pathlib import Path
        from media_engine import discover_tools
        ffmpeg, _probe = discover_tools()
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "box.mp4"
            subprocess.run([ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=black:s=64x36:d=0.4:r=10", "-vf",
                            "drawbox=x=20:y=10:w=20:h=14:color=white:t=fill", "-pix_fmt", "yuv420p", str(source)],
                           check=True)
            entry = rm.key_asset_video(source, Path(folder) / "keyed", "Box on black", key="black",
                                       source_url="test", licence="CC0", credit="")
            self.assertEqual(entry["id"], "keyed:box-on-black")
            self.assertTrue(entry["alpha"])
            info = overlay_renderer.movie_info(Path(folder) / "keyed" / entry["file"])
            self.assertTrue(info["alpha"])
            self.assertEqual([e["id"] for e in rm.keyed_assets(Path(folder) / "keyed")], ["keyed:box-on-black"])
            with self.assertRaises(rm.MomentError):
                rm.key_filter("purple")

    def test_frames_are_read_in_batches_through_the_guard(self):
        """Architecture audit (17 Nov 2026): one FFmpeg per frame, started outside proc_guard and with no limit.
        Now up to FRAME_BATCH frames per run, each run through proc_guard.run with a timeout, in the asked order."""
        import subprocess
        import tempfile
        from pathlib import Path
        from unittest import mock
        import proc_guard
        from media_engine import discover_tools
        ffmpeg, _probe = discover_tools()
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "colours.mp4"
            subprocess.run([ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=red:s=64x36:d=1:r=10", "-f", "lavfi",
                            "-i", "color=blue:s=64x36:d=1:r=10", "-filter_complex", "[0][1]concat=n=2:v=1[v]",
                            "-map", "[v]", "-pix_fmt", "yuv420p", str(source)], check=True)
            times = [0.2, 1.5, 0.5] * 6  # 18 frames: two runs.
            with mock.patch.object(proc_guard, "run", wraps=proc_guard.run) as guarded:
                frames = rm.video_frames(source, times, width=32)
            self.assertEqual(guarded.call_count, 2)
            self.assertTrue(all(call.kwargs.get("timeout") for call in guarded.call_args_list))
            self.assertEqual(len(frames), len(times))
            reds = [bool(frame[..., 0].mean() > frame[..., 2].mean()) for frame in frames]
            self.assertEqual(reds, [True, False, True] * 6)

    def test_the_colour_match_takes_a_warm_cast_out_of_the_whites_and_keeps_highlights(self):
        import numpy as np
        rng = np.random.default_rng(1)
        warm = np.clip(rng.uniform(0, 1, (40, 40, 3)) * [1.0, 0.9, 0.7] + [0.0, 0.0, 0.0], 0, 1).astype(np.float32)
        warm[:10] = [0.95, 0.9, 0.72]                      # a cream wall: the whites with a warm cast
        neutral = rng.uniform(0, 1, (40, 40, 3)).astype(np.float32)
        params = rm.colour_match([neutral], [warm], strength=0.4, white_balance=1.0)
        out = rm.apply_colour(params, warm)
        lab_in, lab_out = rm._lab(warm[:10].reshape(1, -1, 3))[0], rm._lab(out[:10].reshape(1, -1, 3))[0]
        self.assertLess(abs(float(lab_out[:, 2].mean())), abs(float(lab_in[:, 2].mean())) / 2)  # less yellow
        self.assertLess(float(rm._lab(out.reshape(1, -1, 3))[0][:, 0].max()), 99.5)          # nothing clips


class RingTurnsBad(unittest.TestCase):
    def test_the_same_ring_eases_from_grey_to_red_while_its_segments_keep_filling(self):
        params = {"from": 0, "to": 9, "ring": 0.6, "count_ms": 600, "warn_ms": 1200, "warn_fade_ms": 600,
                  "x": 0.5, "y": 0.35, "size": 0.7}
        plan = rm.moment_plan("value_ring", W, H, FPS, 3000, params)
        ids = {layer["id"] for layer in plan["layers"]}
        self.assertFalse(any(i.startswith("warn-seg") for i in ids))          # no second, separate red ring
        self.assertTrue({"seg0", "seg0-warn"} <= ids)

        def colour(t):
            frame = overlay_renderer.render_frame(plan, t).astype(int)
            seen = frame[..., 3] > 40
            red = int(((frame[..., 0] - frame[..., 2] > 60) & seen).sum())
            grey = int(((abs(frame[..., 0] - frame[..., 2]) < 20) & (frame[..., 0] > 150) & seen).sum())
            ring = seen & (frame[..., 0] > 80)                # the ring's strokes (not the dark disc behind them)
            redness = float((frame[..., 0] - frame[..., 2])[ring].mean())
            return red, grey, int(seen.sum()), redness

        # The owner's round-2c point: the SAME ring eases its colour from grey to red (17 Nov 2026: the test asked for
        # pure grey and pure red pixels half way, which only a half-grey, half-red ring has; a true colour ease is in
        # between everywhere half way - checked here as redness that rises from none, through the middle, to red).
        before, middle, after = colour(1100), colour(1500), colour(2600)
        self.assertEqual(before[0], 0)
        self.assertGreater(before[1], 0)                      # a grey ring first
        self.assertLess(before[3], 10)
        self.assertGreater(middle[3], 15)                     # half way: in between ...
        self.assertLess(middle[3], 0.7 * after[3])            # ... not yet red
        self.assertGreater(after[0], middle[0])
        self.assertLess(after[1], before[1])
        self.assertGreater(after[2], before[2])               # the segments went on filling while it turned red


class Command(unittest.TestCase):
    def test_insert_ui_moment_places_a_motion_overlay_clip_in_one_undo(self):
        rm.attach(Editor)
        editor = Editor(Project.new("Moments"))
        before = len(editor.project.clips)
        result = editor.insert_ui_moment("inverted_word", 1000, 600, {"text": "لیکن"})
        clip = editor.project.clip(result["clip_id"])
        source = editor.project.source(clip.source_id)
        self.assertEqual(source.graphic.kind, "motion_overlay")
        self.assertEqual((clip.start_ms, clip.duration_ms), (1000, 600))
        self.assertTrue(editor.project.track(clip.track_id).name.startswith("Motion overlay"))
        overlay_renderer.validate_plan(source.graphic.overlay, check_files=False)
        editor.undo()
        self.assertEqual(len(editor.project.clips), before)

    def test_reference_steps_map_events_to_the_owner_timeline(self):
        events = [{"t": 2.1, "end": 2.5, "technique": "keyword_colour"}, {"t": 0.1, "end": 2.8,
                                                                          "technique": "counter_roll"}]
        pairs = rm.align_words(REF, OWN)
        keep = [[0, 8000]]
        steps = rm.reference_steps(events, lambda ms: rm.to_timeline(rm.map_time(ms, REF, OWN, pairs), keep),
                                   {0: {"params": {"text": "BUT"}}})
        self.assertEqual(len(steps), 1)
        self.assertEqual(steps[0]["args"]["moment"], "inverted_word")
        self.assertEqual(steps[0]["args"]["start_ms"], 5000)
        self.assertEqual(steps[0]["args"]["duration_ms"], 800)


if __name__ == "__main__":
    unittest.main()
