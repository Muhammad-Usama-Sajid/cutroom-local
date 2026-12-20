"""The readability rules (plan v2 B6, section 6.5 row 9; rules_engine): 17 characters a second, a 0.7 s minimum
caption, hold times for titles, 28 px text at 1080p, safe margins, 4.5:1 contrast - each finding says why, and the
fixes only do what is safe: a too-short or too-fast caption and a short title are lengthened into the gap after
them (never over the next clip), text is moved inside the safe margin, a small font is enlarged when its box can
grow, text without a box gets an outline. Every fix step runs through the command layer and makes its finding go
away."""

import unittest

import command_catalog
import command_layer
from effects import Graphic
from project import Editor, Project, Source
import rules_engine
from rules_engine import Rule, STARTER, STARTER_IDS, contrast_ratio, relative_luminance


def talk_project(*, height: int = 1080):
    editor = Editor(Project.new("Talk"))
    editor.set_sequence_settings(width=round(height * 16 / 9), height=height, fps=30)
    talk = Source("src-talk", "C:/cutroom-fixture/talk.mp4", "talk.mp4", "Video", 60000, True, True, 1920, 1080, 30.0)
    source = editor.add_source(talk)
    editor.add_clip(source, "v1", start_ms=0, in_ms=0, duration_ms=20000)
    return editor


def caption_track(editor) -> str:
    track = editor.add_track("Video")
    editor.rename_track(track, "Captions")
    return track


def rule_for(check: str, **action) -> Rule:
    starter = next(item for item in STARTER if item["action"].get("check") == check)
    rule = Rule.from_dict(starter)
    rule.action = {**rule.action, **action}
    return rule


def found(project, rule, ctx=None):
    return rules_engine.findings(project, [rule], ctx or {})


def text(editor, track, start, duration, words, **fields):
    values = {"x": 200, "y": 800, "width": 1200, "height": 120, "font_size": 48, **fields}
    graphic = Graphic(kind="text", text=words, **values)
    return editor.add_graphic(graphic, track, start, duration, name="Caption")


def apply(editor, steps):
    """Run fix steps through the command layer, as the review's Apply does (a graphic arrives as a dict)."""
    from command_args import coerce
    command_catalog.install_commands()
    for step in steps:
        spec = command_layer.get(step["cmd"])
        getattr(editor, spec.method)(**coerce(spec, command_layer.validate(spec, step["args"])))


class RuleTableTests(unittest.TestCase):
    def test_the_starter_rules_carry_the_readability_values_and_their_why(self):
        for rule_id in ("starter.readability.hold", "starter.readability.text_size", "starter.readability.safe_margins",
                        "starter.readability.contrast"):
            self.assertIn(rule_id, STARTER_IDS)
        self.assertEqual(rule_for("caption_duration").action["min_ms"], 700, "0.7 s minimum caption")
        # One caption speed rule (question 57, 14 November 2026): no number of its own, subtitles' limits.
        self.assertNotIn("max_cps", rule_for("caption_reading_speed").action)
        self.assertEqual(rule_for("text_size").action["min_px"], 28)
        self.assertEqual(rule_for("safe_margins").action["margin"], 0.05)
        self.assertEqual(rule_for("text_contrast").action["min_ratio"], 4.5)
        for check in ("title_hold", "text_size", "safe_margins", "text_contrast"):
            self.assertIn(check, rules_engine.CHECKS)
        for why in rules_engine.WHY.values():
            self.assertTrue(why and why[0].islower(), "A plain reason that fits in a sentence")
        self.assertAlmostEqual(contrast_ratio("#ffffff", "#000000"), 21.0, places=3)
        self.assertLess(contrast_ratio("#777777", "#ffffff"), 4.5)
        self.assertGreater(contrast_ratio("#767676", "#ffffff"), 4.5)
        self.assertEqual(relative_luminance("#000000"), 0.0)


class HoldAndLengthenTests(unittest.TestCase):
    def test_a_short_caption_is_lengthened_into_the_gap_but_never_over_the_next_one(self):
        editor = talk_project()
        track = caption_track(editor)
        short = text(editor, track, 1000, 500, "hi")
        crowded = text(editor, track, 5000, 500, "hey")
        text(editor, track, 5600, 2000, "the next caption starts 100 ms after the room ends")
        rule = rule_for("caption_duration")
        findings = found(editor.project, rule)
        self.assertEqual({finding.key for finding in findings}, {f"short:{short}", f"short:{crowded}"})
        self.assertIn("0.70 s", findings[0].text)
        steps = rules_engine.fixes(editor.project, findings, [rule])
        self.assertEqual([(step["cmd"], step["args"]) for step in steps],
                         [("clip.trim", {"clip_id": short, "in_ms": 0, "out_ms": 700})], "Only the one with room")
        self.assertIn(rules_engine.WHY["caption_duration"], steps[0]["reason"])
        apply(editor, steps)
        self.assertEqual(editor.project.clip(short).duration_ms, 700)
        self.assertEqual({finding.key for finding in found(editor.project, rule)}, {f"short:{crowded}"})

    def test_a_fast_caption_is_lengthened_to_its_reading_time(self):
        editor = talk_project()
        track = caption_track(editor)
        fast = text(editor, track, 1000, 2000, "c" * 51)   # 25.5 cps; 3 s at 17 cps.
        rule = rule_for("caption_reading_speed")
        findings = found(editor.project, rule)
        self.assertEqual([finding.key for finding in findings], [f"cps:{fast}"])
        steps = rules_engine.fixes(editor.project, findings, [rule])
        self.assertEqual(steps[0]["args"], {"clip_id": fast, "in_ms": 0, "out_ms": 3000})
        apply(editor, steps)
        self.assertEqual(found(editor.project, rule), [])

    def test_one_caption_speed_rule_with_the_captions_cutroom_makes(self):
        """Question 57 (14 November 2026): the reading-speed rule uses subtitles.too_fast - 20 a second in English
        and Urdu / Arabic (base letters only), 22 in Hindi - not its own 17; the owner's own number still wins."""
        editor = talk_project()
        track = caption_track(editor)
        english18 = text(editor, track, 0, 2000, "c" * 36)
        english21 = text(editor, track, 2000, 2000, "d" * 42)
        text(editor, track, 4000, 2000, "بِسْمِ اللّٰهِ الرَّحْمٰنِ " * 2)  # 31 base letters, 53 with harakat
        text(editor, track, 6000, 2000, "क" * 42)  # Hindi at 21 a second
        rule = rule_for("caption_reading_speed")
        findings = found(editor.project, rule)
        self.assertEqual([finding.key for finding in findings], [f"cps:{english21}"])
        self.assertIn("21 characters per second (at most 20)", findings[0].text)
        old = rule_for("caption_reading_speed", max_cps=17.0)  # A stored starter rule never edited (version 1).
        self.assertEqual([finding.key for finding in found(editor.project, old)], [f"cps:{english21}"])
        own = rule_for("caption_reading_speed", max_cps=15.0)
        own.version = 2  # The owner's own number.
        self.assertEqual({finding.key for finding in found(editor.project, own)} & {f"cps:{english18}"},
                         {f"cps:{english18}"})

    def test_a_fast_caption_without_room_to_read_comfortably_is_lengthened_to_the_limit(self):
        editor = talk_project()
        track = caption_track(editor)
        fast = text(editor, track, 1000, 2000, "c" * 51)   # 25.5 a second; 3 s to read comfortably, 2.55 s at 20.
        text(editor, track, 3600, 2000, "the next caption")
        rule = rule_for("caption_reading_speed")
        steps = rules_engine.fixes(editor.project, found(editor.project, rule), [rule])
        self.assertEqual([step["args"] for step in steps], [{"clip_id": fast, "in_ms": 0, "out_ms": 2550}])
        apply(editor, steps)
        self.assertEqual(found(editor.project, rule), [])

    def test_a_title_holds_one_and_a_half_seconds_plus_its_reading_time(self):
        editor = talk_project()
        title = editor.add_graphic(Graphic(kind="text", text="Hello world", x=200, y=200, width=1200, height=120,
                                           font_size=60), "v2", 2000, 1000, name="Title")
        rule = rule_for("title_hold")
        findings = found(editor.project, rule)
        self.assertEqual([finding.key for finding in findings], [f"hold:{title}"])
        self.assertIn("needs 2.15 s", findings[0].text, findings[0].text)   # 1500 + 11 / 17 s
        self.assertIn(rules_engine.WHY["title_hold"], findings[0].text)
        steps = rules_engine.fixes(editor.project, findings, [rule])
        self.assertEqual(steps[0]["args"]["out_ms"], 2148)
        apply(editor, steps)
        self.assertEqual(found(editor.project, rule), [])
        track = caption_track(editor)
        caption = text(editor, track, 0, 1000, "Hello world")
        self.assertEqual(found(editor.project, rule), [], f"Captions are not titles ({caption})")

    def test_a_cut_through_a_title_is_judged_as_one_showing(self):
        """A ripple cut through a 5 s title leaves two pieces that touch: the viewer reads one title for 4 s, so
        neither the hold nor the margin rule counts a new problem; a change to its look goes to both pieces."""
        editor = talk_project()
        title = editor.add_graphic(Graphic(kind="text", text="Hello world", x=10, y=200, width=1200, height=120,
                                           font_size=60), "v2", 0, 5000, name="Title")
        hold, margin = rule_for("title_hold"), rule_for("safe_margins")
        self.assertEqual([finding.key for finding in found(editor.project, margin)], [f"margin:{title}"])
        editor.extract_range(1000, 2000)
        self.assertEqual(len([clip for clip in editor.project.clips if clip.track_id == "v2"]), 2)
        self.assertEqual(found(editor.project, hold), [], "0-1 s and 1-4 s are one 4 s title")
        findings = found(editor.project, margin)
        self.assertEqual([finding.key for finding in findings], [f"margin:{title}"], "Still one problem, not two")
        steps = rules_engine.fixes(editor.project, findings, [margin])
        self.assertEqual(len(steps), 2, "Both pieces move, so the title does not jump at the cut")
        apply(editor, steps)
        self.assertEqual(found(editor.project, margin), [])
        self.assertEqual({editor.project.source(clip.source_id).graphic.x for clip in editor.project.clips
                          if clip.track_id == "v2"}, {96.0})
        # Cut so that what is left is too short: the hold counts the showing and lengthens its last piece.
        editor = talk_project()
        editor.add_graphic(Graphic(kind="text", text="Hello world", x=200, y=200, width=1200, height=120,
                                   font_size=60), "v2", 0, 2600, name="Title")
        editor.extract_range(1000, 2000)
        findings = found(editor.project, hold)
        self.assertEqual(len(findings), 1)
        self.assertIn("shows for 1.60 s; it needs 2.15 s", findings[0].text)
        steps = rules_engine.fixes(editor.project, findings, [hold])
        last = max((clip for clip in editor.project.clips if clip.track_id == "v2"), key=lambda clip: clip.start_ms)
        self.assertEqual((steps[0]["args"]["clip_id"], steps[0]["args"]["out_ms"] - steps[0]["args"]["in_ms"]),
                         (last.id, 1148), "The last piece grows by 0.55 s")
        apply(editor, steps)
        self.assertEqual(found(editor.project, hold), [])

    def test_nothing_is_lengthened_past_the_sequence_end(self):
        editor = talk_project()
        track = caption_track(editor)
        last = text(editor, track, 19600, 400, "bye")
        rule = rule_for("caption_duration")
        self.assertEqual(rules_engine.fixes(editor.project, found(editor.project, rule), [rule]), [], last)


class SizeMarginContrastTests(unittest.TestCase):
    def test_small_text_is_enlarged_to_28_px_at_1080p_scaled_with_the_frame(self):
        editor = talk_project()
        track = caption_track(editor)
        small = text(editor, track, 0, 2000, "tiny words", font_size=20)
        fine = text(editor, track, 3000, 2000, "fine words", font_size=28)
        rule = rule_for("text_size")
        findings = found(editor.project, rule)
        self.assertEqual([finding.key for finding in findings], [f"size:{small}"], fine)
        self.assertIn("20 px text at 1080p", findings[0].text)
        steps = rules_engine.fixes(editor.project, findings, [rule])
        self.assertEqual(steps[0]["cmd"], "graphic.update")
        self.assertEqual(steps[0]["args"]["graphic"]["font_size"], 28.0)
        self.assertEqual(steps[0]["args"]["graphic"]["height"], 120.0, "The box was tall enough already")
        apply(editor, steps)
        self.assertEqual(found(editor.project, rule), [])
        small_frame = talk_project(height=720)
        track = caption_track(small_frame)
        tiny = text(small_frame, track, 0, 2000, "tiny", y=400, font_size=15, height=16)
        findings = found(small_frame.project, rule)
        self.assertEqual([finding.key for finding in findings], [f"size:{tiny}"])
        steps = rules_engine.fixes(small_frame.project, findings, [rule])
        self.assertAlmostEqual(steps[0]["args"]["graphic"]["font_size"], 28 * 720 / 1080, places=1)
        self.assertAlmostEqual(steps[0]["args"]["graphic"]["height"], round(28 * 720 / 1080 * 1.4, 1), places=1,
                               msg="A one-line box grows with the font")

    def test_text_at_the_edge_is_moved_inside_the_safe_margin(self):
        editor = talk_project()
        track = caption_track(editor)
        edge = text(editor, track, 0, 2000, "at the edge", x=10, y=1000)
        wide = text(editor, track, 3000, 2000, "too wide to fit", x=0, width=1900)
        rule = rule_for("safe_margins")
        findings = found(editor.project, rule)
        self.assertEqual({finding.key for finding in findings}, {f"margin:{edge}", f"margin:{wide}"})
        self.assertIn("5 % safe margin", findings[0].text)
        steps = rules_engine.fixes(editor.project, findings, [rule])
        self.assertEqual([step["args"]["clip_id"] for step in steps], [edge], "The too-wide one has no safe fix")
        self.assertEqual((steps[0]["args"]["graphic"]["x"], steps[0]["args"]["graphic"]["y"]), (96.0, 906.0))
        apply(editor, steps)
        self.assertEqual({finding.key for finding in found(editor.project, rule)}, {f"margin:{wide}"})

    def test_contrast_against_the_box_the_outline_or_the_measured_picture(self):
        editor = talk_project()
        track = caption_track(editor)
        boxed = text(editor, track, 0, 2000, "white on near white", color="#ffffff", background="#eeeeee")
        outlined = text(editor, track, 3000, 2000, "yellow with a white outline", color="#ffff00",
                        stroke_color="#ffffff", stroke_width=3.0)
        strong = text(editor, track, 6000, 2000, "white with a black outline", color="#ffffff", stroke_color="#000000",
                      stroke_width=3.0)
        bare = text(editor, track, 9000, 2000, "grey without a box", color="#888888")
        rule = rule_for("text_contrast")
        findings = found(editor.project, rule)
        self.assertEqual({finding.key for finding in findings}, {f"contrast:{boxed}", f"contrast:{outlined}"},
                         f"{strong} passes; {bare} has no known backdrop")
        self.assertIn("against its background box", next(f.text for f in findings if f.key == f"contrast:{boxed}"))
        steps = rules_engine.fixes(editor.project, findings, [rule])
        self.assertEqual([step["args"]["clip_id"] for step in steps], [outlined], "A box's colour is not changed")
        self.assertEqual(steps[0]["args"]["graphic"]["stroke_color"], "#000000", "Black contrasts more with yellow")
        self.assertEqual(steps[0]["args"]["graphic"]["stroke_width"], 3.0, "A thick outline keeps its width")
        self.assertIn("black outline", steps[0]["reason"])
        apply(editor, steps)
        self.assertEqual({finding.key for finding in found(editor.project, rule)}, {f"contrast:{boxed}"})
        # The critic measured the picture: a bright picture under grey text is a finding, and the fix is an outline.
        measured = found(editor.project, rule, {"frame_luma": lambda project, at_ms: 230.0})
        self.assertIn(f"contrast:{bare}", {finding.key for finding in measured})
        steps = rules_engine.fixes(editor.project, measured, [rule], {"frame_luma": lambda project, at_ms: 230.0})
        step = next(step for step in steps if step["args"]["clip_id"] == bare)
        self.assertEqual((step["args"]["graphic"]["stroke_color"], step["args"]["graphic"]["stroke_width"]), ("#000000", 2.7))

    def test_a_new_title_nobody_placed_starts_inside_the_safe_margin(self):
        """effects.Graphic's default box (80, 80) reaches into the 5 % margin above 1600 px (96 x 54 at 1080p):
        Editor.add_graphic places such a text inside it; text placed on purpose and shapes stay where they are."""
        rule = rule_for("safe_margins")
        for (width, height), expected in (((1920, 1080), (96.0, 80)), ((1080, 1920), (80, 96.0)),
                                          ((3840, 2160), (192.0, 108.0)), ((1280, 720), (80, 80))):
            editor = Editor(Project.new("Placed"))
            editor.set_sequence_settings(width=width, height=height, fps=30)
            clip = editor.add_graphic(Graphic(kind="text", text="Hello"), "v2", 0, 3000)
            graphic = editor.project.source(editor.project.clip(clip).source_id).graphic
            self.assertEqual((graphic.x, graphic.y), expected, (width, height))
            self.assertEqual(found(editor.project, rule), [], (width, height))
        editor = talk_project()
        edge = editor.add_graphic(Graphic(kind="text", text="Edge", x=10, y=80), "v2", 0, 3000)
        shape = editor.add_graphic(Graphic(kind="rectangle", text=""), "v2", 3000, 3000)
        self.assertEqual(editor.project.source(editor.project.clip(edge).source_id).graphic.x, 10)
        self.assertEqual(editor.project.source(editor.project.clip(shape).source_id).graphic.x, 80)

    def test_one_graphic_update_per_clip_carries_every_change(self):
        editor = talk_project()
        track = caption_track(editor)
        clip = text(editor, track, 0, 2000, "small, at the edge, yellow on white", x=5, font_size=20, color="#ffff00",
                    stroke_color="#ffffff", stroke_width=3.0)
        rules = [rule_for("text_size"), rule_for("safe_margins"), rule_for("text_contrast")]
        findings = rules_engine.findings(editor.project, rules)
        self.assertEqual(len(findings), 3)
        steps = rules_engine.fixes(editor.project, findings, rules)
        self.assertEqual(len(steps), 1)
        graphic = steps[0]["args"]["graphic"]
        self.assertEqual((graphic["font_size"], graphic["x"], graphic["stroke_color"]), (28.0, 96.0, "#000000"))
        self.assertEqual(steps[0]["reason"].count("Rule '"), 3)
        apply(editor, steps)
        self.assertEqual(rules_engine.findings(editor.project, rules), [], clip)


if __name__ == "__main__":
    unittest.main()
