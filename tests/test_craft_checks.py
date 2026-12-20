"""Task CRAFT (research r11 "critic", r5 "playbook" Part 6): the craft rule area of rules_engine - pace against the
video type or its style, the longest unchanged picture, rhythm, dead air, graphics and words on screen at once,
fonts / colours / caption styles, motion consistency, the hook, the opening fade, a silent video, weak shots and
repeated layouts - each with measured / target / fix; recitation exempt; advisory checks only in the review; the
T0 checks in milliseconds on a 1 200-clip project; and the owner's tuning (CraftLog -> proposals -> the Rules
inbox -> a rule that wins by precedence)."""

from copy import deepcopy
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import craft_checks
import rules_engine
from effects import Graphic, Keyframe, new_effect
from project import Clip, Editor, Project, Source, Track
from rules_engine import Finding, Rule, STARTER


def craft_rule(check: str, **action) -> Rule:
    rule = Rule.from_dict(next(item for item in STARTER if item["action"].get("check") == check))
    rule.action = {**rule.action, **action}
    return rule


def found(project, check, ctx=None, **action):
    return rules_engine.findings(project, [craft_rule(check, **action)], {"craft_review": True, **(ctx or {})})


class Build:
    """A project made straight from its records (fast enough for 1 200 clips)."""

    def __init__(self, width=1920, height=1080):
        self.project = Project(width=width, height=height, fps=30, tracks=[
            Track("v1", "V1", "Video"), Track("v2", "V2", "Video"), Track("g", "Titles", "Video"),
            Track("c", "Captions", "Video"), Track("a1", "A1", "Audio")])
        self.count = 0

    def _id(self, prefix):
        self.count += 1
        return f"{prefix}{self.count}"

    def source(self, source_id, media_type="Video", *, audio=True, words=None, protected=None, duration=3_600_000,
               **fields):
        if not any(source.id == source_id for source in self.project.sources):
            source = Source(source_id, f"C:/cutroom-fixture/{source_id}.mp4", source_id, media_type, duration,
                            media_type != "Audio", audio, width=1920, height=1080, fps=30.0, **fields)
            source.transcript_words = [list(item) for item in (words or [])]
            source.protected_ranges = [list(item) for item in (protected or [])]
            self.project.sources.append(source)
        return source_id

    def clip(self, source_id, start, duration, *, in_ms=None, track="v1", effects=None, **fields):
        clip = Clip(self._id("c"), source_id, track, start, start if in_ms is None else in_ms, duration,
                    effects=list(effects or []), **fields)
        self.project.clips.append(clip)
        return clip

    def graphic(self, start, duration, *, track="g", label="", **fields):
        graphic = Graphic(**{"kind": "text", "text": "Title", "x": 100, "y": 100, "width": 400, "height": 100,
                             **fields})
        source = Source(self._id("s"), "", label or "Graphic", "Graphic", duration, True, False, graphic=graphic)
        self.project.sources.append(source)
        clip = Clip(self._id("g"), source.id, track, start, 0, duration, label=label)
        self.project.clips.append(clip)
        return clip


def words_every(start, end, step=400, length=300):
    return [[at, at + length, "word"] for at in range(start, end, step)]


def apply(project, steps):
    import command_catalog
    import command_layer
    from command_args import coerce
    command_catalog.install_commands()
    editor = Editor(project)
    for step in steps:
        spec = command_layer.get(step["cmd"])
        getattr(editor, spec.method)(**coerce(spec, command_layer.validate(spec, step["args"])))
    return editor.project


class StarterTests(unittest.TestCase):
    def test_the_craft_area_its_rules_and_their_kinds(self):
        craft = [item for item in STARTER if item["area"] == "Craft"]
        self.assertIn("Craft", rules_engine.AREAS)
        self.assertEqual({item["action"]["check"] for item in craft}, set(craft_checks.CHECKS))
        for item in craft:
            rule = rules_engine.validate_rule(Rule.from_dict(item))
            self.assertEqual(rule.kind, "preference", "The validator never refuses a step for a craft rule")
            self.assertNotIn(rule.kind, rules_engine.STEP_KINDS)
            self.assertIn(rule.action["check"], rules_engine.CHECKS)
        rules = [Rule.from_dict(item) for item in craft]
        self.assertEqual(rules_engine.prompt_text(rules), "", "Craft rules are not listed in the prompt one by one")

    def test_finding_equality_is_unchanged_by_the_new_fields(self):
        first = Finding("r", "k", "t", 1, "limit", 0, measured=3.0, target="x", fix=({"cmd": "a"},),
                        severity="soft")
        self.assertEqual(first, Finding("r", "k", "t", 1, "limit", 0))
        self.assertEqual(hash(first), hash(Finding("r", "k", "t", 1, "limit", 0)))


class TypeTests(unittest.TestCase):
    def test_video_type(self):
        talk = Build()
        talk.clip(talk.source("talk", words=words_every(0, 60000)), 0, 60000)
        self.assertEqual(craft_checks.video_type(talk.project), "talk")
        self.assertEqual(craft_checks.video_type(talk.project, {"video_type": "mg"}), "mg")
        self.assertEqual(craft_checks.video_type(talk.project, {"derived": True}), "short")
        self.assertEqual(craft_checks.video_type(talk.project, {"goal": "daily_short"}), "short")
        vertical = Build(1080, 1920)
        vertical.clip(vertical.source("x"), 0, 30000)
        self.assertEqual(craft_checks.video_type(vertical.project), "short")
        # A vertical video of 3 minutes or less is a Short whatever the goal says (natural edit 4 of IMG_7188, 17 Nov
        # 2026: a 51 s vertical talk was judged against a long talk's 3.6-19 s shots and told to cut less).
        self.assertEqual(craft_checks.video_type(vertical.project, {"goal": "podcast"}), "short")
        self.assertEqual(craft_checks.video_type(vertical.project, {"goal": "clean_talk"}), "short")
        self.assertEqual(craft_checks.video_type(vertical.project, {"video_type": "talk"}), "talk", "a set type wins")
        long_vertical = Build(1080, 1920)
        long_vertical.clip(long_vertical.source("x", words=words_every(0, 240000)), 0, 240000)
        self.assertEqual(craft_checks.video_type(long_vertical.project, {"goal": "clean_talk"}), "talk")
        # The study's numbers for a Short (55 professional Shorts, 18 Nov 2026): the picture never stands still
        # longer than about 1.5 s (2 s allowed), the typical shot at most 3 s.
        rules = {rule["id"]: rule for rule in craft_checks.starter_rules()}
        self.assertEqual(rules["starter.craft.long_static"]["action"]["max_ms_short"], 2000)
        self.assertEqual(rules["starter.craft.pace"]["action"]["max_ms_short"], 3000)
        life = Build()
        life.clip(life.source("family", audio=False), 0, 20000)
        self.assertEqual(craft_checks.video_type(life.project), "life")
        for start in range(0, 20000, 4000):
            life.graphic(start, 3000, text=f"T{start}")
        self.assertEqual(craft_checks.video_type(life.project), "mg")
        self.assertEqual(craft_checks.video_type(life.project, {"before": talk.project}), "talk",
                         "The video before the plan decides: a plan cannot change its own limits")


class PaceTests(unittest.TestCase):
    def shots(self, length, count, source="family"):
        build = Build()
        build.source(source, audio=False)
        for index in range(count):
            build.clip(source, index * length, length, in_ms=index * (length + 5000))
        return build

    def test_too_slow_and_too_fast_against_the_type(self):
        slow = found(self.shots(10000, 6).project, "pace_norm")
        self.assertEqual([item.key for item in slow], ["pace:slow"])
        self.assertEqual((slow[0].measured, slow[0].severity), (10000, "soft"))
        self.assertIn("1.5 s-6.4 s", slow[0].target)
        self.assertEqual(found(self.shots(3000, 8).project, "pace_norm"), [])
        fast = found(self.shots(1000, 25).project, "pace_norm")
        self.assertEqual([item.key for item in fast], ["pace:fast"])

    def test_a_learned_style_replaces_the_type(self):
        project = self.shots(3000, 8).project
        style = found(project, "pace_norm", {"style_dna": {"pace": 0}})  # 12 s shots wanted: 7.2-19.2 s.
        self.assertEqual([item.key for item in style], ["pace:fast"])
        self.assertIn("learned style", style[0].target)

    def test_a_split_is_not_a_cut_and_a_talks_removed_pause_is_not_a_new_shot(self):
        build = Build()
        talk = build.source("talk", words=words_every(0, 3_000_000))
        for index in range(10):  # Ten pieces with 1 s removed between them: one shot for a talk.
            build.clip(talk, index * 5000, 5000, in_ms=index * 6000)
        self.assertEqual(craft_checks.video_type(build.project), "talk")
        self.assertEqual([item.key for item in found(build.project, "pace_norm")], [],
                         "Too few shots to judge: the removed pauses are not shots")
        joined = Build()
        family = joined.source("family", audio=False)
        for index in range(6):
            joined.clip(family, index * 3000, 3000, in_ms=index * 3000)  # A clip split in six: one shot.
        self.assertEqual(craft_checks.facts(joined.project).joins(), {})


class StaticAndRhythmTests(unittest.TestCase):
    def test_the_longest_unchanged_picture_and_recitation(self):
        build = Build()
        talk = build.source("talk", words=words_every(0, 60000))
        build.clip(talk, 0, 60000)
        static = found(build.project, "long_static")
        self.assertEqual(len(static), 1)
        self.assertEqual((static[0].measured, static[0].at_ms, static[0].end_ms), (60000, 0, 60000))
        self.assertIn("at most 30.0 s", static[0].target)
        build.graphic(20000, 5000)  # A title in and out breaks the stretch: 20 s, 5 s, 35 s.
        self.assertEqual([item.measured for item in found(build.project, "long_static")], [35000])
        recited = Build()
        quran = recited.source("talk", words=words_every(0, 60000), protected=[[5000, 40000]])
        recited.clip(quran, 0, 60000)
        self.assertEqual(found(recited.project, "long_static"), [], "Recitation time is not counted")

    def test_a_zoom_is_a_visual_change(self):
        build = Build()
        build.source("talk", words=words_every(0, 50000))
        transform = new_effect("transform")
        transform.keyframes["scale"] = [Keyframe(25000, 1.0), Keyframe(26000, 1.1)]
        build.clip("talk", 0, 50000, effects=[transform])
        self.assertEqual(found(build.project, "long_static"), [])

    def test_rhythm_is_advisory_and_finds_a_metronome(self):
        build = Build()
        build.source("family", audio=False)
        for index in range(30):
            build.clip("family", index * 2000, 2000, in_ms=index * 7000)
        self.assertEqual(rules_engine.findings(build.project, [craft_rule("rhythm_spread")], {}), [],
                         "Advisory: nothing outside the review")
        even = found(build.project, "rhythm_spread")
        self.assertEqual([(item.key, item.severity) for item in even], [("rhythm", "advisory")])
        self.assertIn("metronome", even[0].text)


class DeadAirTests(unittest.TestCase):
    def test_a_silence_its_fix_the_pause_after_a_verse_and_music(self):
        build = Build()
        words = words_every(0, 10000) + words_every(13000, 30000) + words_every(32000, 40000)
        talk = build.source("talk", words=words, protected=[[27000, 29800]])
        build.clip(talk, 0, 40000)
        air = found(build.project, "dead_air")
        self.assertEqual(len(air), 1, "The 3 s gap; the 2 s gap right after the verse (ends 29.8 s) is not dead air")
        gap = air[0]
        self.assertEqual((gap.at_ms, gap.end_ms), (9900, 13000))
        self.assertEqual(gap.fix[0]["cmd"], "timeline.extract")
        self.assertEqual(gap.fix[0]["args"], {"start_ms": 10050, "end_ms": 12850})
        after = apply(build.project, gap.fix)
        self.assertEqual(found(after, "dead_air"), [], "The fix closes the gap")
        build.clip(build.source("nasheed", "Audio"), 9000, 5000, track="a1")
        self.assertEqual(found(build.project, "dead_air"), [], "Other sound fills the silence")

    def test_no_words_no_judgement(self):
        build = Build()
        build.clip(build.source("family"), 0, 20000)
        self.assertEqual(found(build.project, "dead_air"), [])


class ScreenTests(unittest.TestCase):
    def base(self):
        build = Build()
        build.clip(build.source("talk", words=words_every(0, 60000)), 0, 60000)
        return build

    def test_overlay_load_counts_graphics_not_captions_and_a_panel_with_its_title(self):
        build = self.base()
        build.graphic(1000, 6000, text="One")
        build.graphic(1000, 6000, text="Two", y=300)
        build.graphic(0, 20000, track="c", text="A caption")
        self.assertEqual(found(build.project, "overlay_load"), [], "Two graphics and a caption: fine in a talk")
        build.graphic(1000, 6000, kind="rectangle", x=90, y=90, width=420, height=120, text="")
        self.assertEqual(found(build.project, "overlay_load"), [], "A panel behind a title counts with it")
        third = build.graphic(3000, 3000, text="Three", y=600)
        load = found(build.project, "overlay_load")
        self.assertEqual([(item.at_ms, item.end_ms, item.measured) for item in load], [(3000, 6000, 3)])
        self.assertEqual(load[0].fix[0]["cmd"], "clip.trim")
        self.assertEqual(load[0].fix[0]["args"]["clip_id"], build.project.clips[1].id,
                         "The fix ends a graphic before the pile-up (the last to start before it)")
        self.assertNotEqual(load[0].fix[0]["args"]["clip_id"], third.id)

    def test_overlay_area(self):
        build = self.base()
        build.graphic(0, 5000, kind="rectangle", text="", x=0, y=0, width=1920, height=600)
        load = found(build.project, "overlay_load")
        self.assertEqual(len(load), 1)
        self.assertIn("20%", load[0].target)

    def test_words_on_screen(self):
        build = self.base()
        build.graphic(0, 5000, track="c", text="one two three four five six seven eight nine ten")
        build.graphic(0, 5000, text="a b c d e")
        self.assertEqual([item.measured for item in found(build.project, "text_density")], [15])
        quran = self.base()
        quran.graphic(0, 5000, track="c", text="one two three four five six seven eight nine ten")
        quran.graphic(0, 5000, text="a b c d e f g h", label="Verse", font_family="Amiri Quran")
        self.assertEqual(found(quran.project, "text_density"), [], "A Quran verse card is exempt")


class StyleTests(unittest.TestCase):
    def test_fonts_per_script_and_the_own_fix(self):
        build = Build()
        build.clip(build.source("talk", words=words_every(0, 60000)), 0, 60000)
        for index, font in enumerate(("Noto Sans", "Noto Sans", "Anton", "Krona One")):
            build.graphic(index * 5000, 3000, text=f"Title {index}", font_family=font)
        build.graphic(30000, 3000, text="\u0628\u06cc\u0627\u0646", font_family="Gulzar")
        build.graphic(35000, 3000, text="\u0646\u0645\u0627\u0632", font_family="Noto Nastaliq Urdu")
        fonts = found(build.project, "fonts")
        self.assertEqual([item.key for item in fonts], ["fonts:latin"], "Urdu fonts count apart: 2 is fine")
        self.assertEqual(fonts[0].measured, 3)
        rules = [craft_rule("fonts")]
        steps = rules_engine.fixes(build.project, fonts, rules, {})
        self.assertEqual(len(steps), 1)
        self.assertEqual((steps[0]["cmd"], steps[0]["args"]["graphic"]["font_family"]), ("graphic.update",
                                                                                          "Noto Sans"))
        self.assertEqual(found(apply(build.project, steps), "fonts"), [], "Cutroom's own fix leaves 2 fonts")

    def test_colours_and_caption_styles(self):
        build = Build()
        build.clip(build.source("talk", words=words_every(0, 60000)), 0, 60000)
        for index, colour in enumerate(("#ffffff", "#ff0000", "#00ff00", "#0000ff", "#ffff00")):
            build.graphic(index * 3000, 2000, text="Title", color=colour)
        build.graphic(20000, 2000, track="c", text="one", font_size=60)
        build.graphic(22000, 2000, track="c", text="two", font_size=40)
        keys = {item.key for item in found(build.project, "text_styles")}
        self.assertEqual(keys, {"colours", "caption_styles:latin"})
        kit = {"colors": {"accent": "#FF0000", "text": "#00FF00"}}
        keys = {item.key for item in found(build.project, "text_styles", {"brand_kit": kit})}
        self.assertEqual(keys, {"caption_styles:latin"}, "The Brand Kit's colours do not count")

    def test_motion_is_advisory(self):
        build = Build()
        build.clip(build.source("family", audio=False), 0, 30000)
        for index, (parameter, values) in enumerate((("opacity", (0, 1)), ("x", (0, 100)), ("scale", (0.5, 1)))):
            transform = new_effect("transform")
            transform.keyframes[parameter] = [Keyframe(0, values[0]), Keyframe(300, values[1])]
            clip = build.graphic(index * 5000, 3000, text=f"T{index}")
            clip.effects.append(transform)
        motion = found(build.project, "motion_consistency", {"video_type": "talk"})
        self.assertEqual([(item.key, item.measured, item.severity) for item in motion],
                         [("motion:moves", 3, "advisory")])
        self.assertEqual(rules_engine.findings(build.project, [craft_rule("motion_consistency")], {}), [])


class HookTests(unittest.TestCase):
    def test_a_short_hooks_late_and_a_title_at_zero_fixes_it(self):
        build = Build(1080, 1920)
        talk = build.source("talk", words=words_every(1200, 30000))
        build.clip(talk, 0, 4000)
        build.clip(talk, 4000, 26000, in_ms=10000)
        keys = {item.key for item in found(build.project, "hook")}
        self.assertEqual(keys, {"hook:speech", "hook:change"}, "First word at 1.2 s, first cut at 4 s")
        build.graphic(0, 2000, text="Why this matters")
        keys = {item.key for item in found(build.project, "hook")}
        self.assertEqual(keys, set(), "The title at 0 s is the hook text; it leaving at 2 s changes the picture")

    def test_a_title_over_black_is_no_hook(self):
        build = Build(1080, 1920)
        build.clip(build.source("family", audio=False), 3000, 27000)
        build.graphic(0, 2000, text="Over black")
        self.assertIn("hook:speech", {item.key for item in found(build.project, "hook")})
        build.graphic(3000, 2000, text="Over the picture", y=400)
        speech = [item for item in found(build.project, "hook") if item.key == "hook:speech"]
        self.assertEqual([item.measured for item in speech], [3000])

    def test_a_talk_only_needs_words_by_ten_seconds(self):
        build = Build()
        build.clip(build.source("talk", words=words_every(4000, 60000)), 0, 60000)
        self.assertEqual(found(build.project, "hook"), [])

    def test_the_opening_fade_and_its_own_fix(self):
        build = Build()
        fade = new_effect("fade")
        fade.params["in_ms"] = 1000
        build.clip(build.source("family", audio=False), 0, 20000, effects=[fade])
        opening = found(build.project, "opening_fade")
        self.assertEqual(len(opening), 1)
        steps = rules_engine.fixes(build.project, opening, [craft_rule("opening_fade")], {})
        self.assertEqual(steps[0]["cmd"], "effect.update")
        self.assertEqual(found(apply(build.project, steps), "opening_fade"), [])


class AdvisoryTests(unittest.TestCase):
    def test_a_silent_video_and_the_scorecard(self):
        build = Build()
        build.clip(build.source("family", audio=False), 0, 20000)
        rules = [Rule.from_dict(item) for item in STARTER if item["area"] == "Craft"]
        self.assertEqual(rules_engine.findings(build.project, [craft_rule("silent_final")], {}), [])
        self.assertEqual([item.key for item in found(build.project, "silent_final")], ["silent"])
        card = {row["check"]: row for row in craft_checks.scorecard(build.project, rules)}
        self.assertEqual(card["silent_final"]["status"], "found")
        self.assertEqual(card["silent_final"]["severity"], "advisory")
        self.assertEqual(card["long_static"]["status"], "found")
        self.assertEqual(card["long_static"]["measured"], 20000)
        self.assertEqual(card["fonts"]["status"], "pass")

    def test_a_weak_shot_from_cached_measures_only(self):
        build = Build()
        build.source("family", audio=False)
        sharp = build.clip("family", 0, 3000, in_ms=0)
        blurred = build.clip("family", 3000, 3000, in_ms=10000)

        def finder(_source, start, end):
            return [{"sharpness": 5.0 if start >= 10000 else 300.0, "luma": 120.0, "motion": 1.0}]
        weak = found(build.project, "weak_shot", {"frame_measures": finder})
        self.assertEqual([item.key for item in weak], [f"weak:{blurred.id}"])
        self.assertNotIn(sharp.id, weak[0].key)
        notes = []
        self.assertEqual(found(build.project, "weak_shot", {"notes": notes}), [])
        self.assertEqual(len(notes), 1, "Without frame measures it says so once and finds nothing")

    def test_the_same_layout_again_and_again(self):
        build = Build()
        build.clip(build.source("family", audio=False), 0, 30000)
        for index in range(4):
            build.graphic(index * 5000, 3000, text=f"Item {index}")
        self.assertEqual([item.measured for item in found(build.project, "repeated_layout")], [4])
        varied = Build()
        varied.clip(varied.source("family", audio=False), 0, 30000)
        for index in range(4):
            varied.graphic(index * 5000, 3000, text=f"Item {index}", x=100 + 800 * (index % 2))
        self.assertEqual(found(varied.project, "repeated_layout"), [])


def overlay(build, start, duration, layers, *, track="o"):
    """A motion overlay clip (motion_overlay.py's graphic: a plan on a canvas the size of the sequence)."""
    width, height = build.project.width, build.project.height
    if not any(item.id == track for item in build.project.tracks):
        build.project.tracks.append(Track(track, "Motion overlay", "Video"))
    plan = {"width": width, "height": height, "fps": [30, 1], "duration_ms": duration, "layers": layers}
    graphic = Graphic(kind="motion_overlay", text="", x=0, y=0, width=width, height=height, overlay=plan)
    source = Source(build._id("s"), "", "Motion overlay", "Graphic", duration, True, False, width, height,
                    graphic=graphic)
    build.project.sources.append(source)
    clip = Clip(build._id("m"), source.id, track, start, 0, duration)
    build.project.clips.append(clip)
    return clip


def card(build, start, duration, graphics, *, track=None):
    """A composition card (title.insert_motion's clip): its own small project the size of the frame, one graphic
    per track; ``graphics`` [(Graphic fields, [Transform effects])]."""
    child = Project.new("Card")
    child.width, child.height, child.fps = build.project.width, build.project.height, 30
    child.tracks = []
    for index, (fields, effects) in enumerate(graphics):
        child.tracks.append(Track(f"t{index}", f"V{index + 1}", "Video"))
        source = Source(f"s{index}", "", f"Layer {index}", "Graphic", duration, True, False,
                        graphic=Graphic(**{"text": "", **fields}))
        child.sources.append(source)
        child.clips.append(Clip(f"c{index}", source.id, f"t{index}", 0, 0, duration, effects=list(effects)))
    track = track or build._id("k")
    build.project.tracks.append(Track(track, "Card", "Video"))
    source = Source(build._id("s"), "", "Card", "Graphic", duration, True, False, child.width, child.height, 30.0,
                    graphic=Graphic(kind="composition", text="", composition=child.to_dict()))
    build.project.sources.append(source)
    clip = Clip(build._id("q"), source.id, track, start, 0, duration)
    build.project.clips.append(clip)
    return clip


def keyed(**keys):
    """A Transform whose parameters move: name=[(time_ms, value), ...]."""
    transform = new_effect("transform")
    for name, points in keys.items():
        transform.keyframes[name] = [Keyframe(at, value) for at, value in points]
    return transform


BAND = {"kind": "rectangle", "x": 100, "y": 1500, "width": 880, "height": 200}
BAND_TEXT = {"kind": "text", "text": "Patience is sweet", "x": 140, "y": 1540, "width": 800, "height": 120}
TOP = {"kind": "rectangle", "x": 100, "y": 200, "width": 880, "height": 200}
TOP_TEXT = {"kind": "text", "text": "A title", "x": 140, "y": 240, "width": 800, "height": 120}


class DrawnAreaTests(unittest.TestCase):
    """A motion overlay and a composition card are clips the size of the frame; the checks measure what their
    layers draw (BRAIN and BAYAN found icons in Shorts judged to cover 100 % of the picture, and every card judged
    to be the same layout)."""

    def short(self):
        build = Build(1080, 1920)
        build.clip(build.source("family", audio=False), 0, 30000)
        return build

    def test_an_icon_overlay_covers_its_icon_not_the_frame(self):
        build = self.short()
        icon = {"id": "icon", "kind": "svg", "file": "C:/cutroom-fixture/star.svg", "size": [230, 230],
                "start_ms": 0, "duration_ms": 3000, "glow": {"color": "#FFD23C", "radius": 10, "strength": 0.9},
                "transform": {"x": 540, "y": 700}}
        clip = overlay(build, 2000, 3000, [icon])
        area = craft_checks.measure(build.project)["area"]
        self.assertAlmostEqual(area, 250 * 250 / (1080 * 1920), delta=0.001)  # About 3 % of the frame, not 100 %.
        self.assertEqual(found(build.project, "overlay_load"), [], "3 % is far under a Short's 40 %")
        self.assertEqual(craft_checks.drawn_boxes(build.project, clip), [(2000, ((415.0, 575.0, 250.0, 250.0),))],
                         "The icon (230 px) and its glow (10 px round it), not the 1080 x 1920 canvas")

    def test_a_moving_overlay_is_followed_over_its_time(self):
        build = self.short()
        pop = {"id": "pop", "kind": "shape", "shape": "rect", "width": 200, "height": 100, "start_ms": 0,
               "duration_ms": 4000, "transform": {"x": [{"t": 0, "v": 200}, {"t": 4000, "v": 800}], "y": 400,
                                                   "scale": [{"t": 0, "v": 0.5}, {"t": 1000, "v": 1.0}],
                                                   "opacity": [{"t": 0, "v": 0}, {"t": 300, "v": 1}]}}
        clip = overlay(build, 0, 4000, [pop])
        frames = craft_checks.drawn_boxes(build.project, clip)
        self.assertEqual(frames[0], (0, ()), "Not drawn while it is see-through")
        later = dict(frames)
        self.assertEqual(later[1000], ((250.0, 350.0, 200.0, 100.0),), "At 1 s: x 350, full size")
        self.assertEqual(later[3800][0][:2], (670.0, 350.0), "It keeps moving right")
        turned = self.short()
        band = {"id": "band", "kind": "shape", "shape": "rect", "width": 100, "height": 1500, "start_ms": 0,
                "duration_ms": 2000, "transform": {"x": 540, "y": 960, "rotation": 30}}
        overlay(turned, 0, 2000, [band])
        area = craft_checks.measure(turned.project)["area"]
        self.assertLess(area, 0.15, "A turned band is measured as strips, not the box round it (about 54 %)")
        self.assertGreater(area, 100 * 1500 / (1080 * 1920))

    def test_the_icon_glow_preset(self):
        import motion_overlay
        with tempfile.TemporaryDirectory(prefix="cutroom-craft-") as folder:
            icon = Path(folder) / "star.svg"
            icon.write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path d="M2 2L22 22"/>'
                            "</svg>", encoding="utf-8")
            plan = motion_overlay.build_plan("icon_glow", 1080, 1920, 30, 2500,
                                             asset={"path": str(icon), "format": "svg", "id": "test:star"})
        build = self.short()
        overlay(build, 1000, 2500, plan["layers"])
        # The halo: 26 % of 1080 px, popped to 1.06, with a glow of 7 % of 1080 px round it.
        side = 0.26 * 1080 * 1.06 + 2 * 0.07 * 1080
        self.assertAlmostEqual(craft_checks.measure(build.project)["area"], side * side / (1080 * 1920), delta=0.003)
        self.assertEqual(found(build.project, "overlay_load"), [])

    def test_light_and_sparkles_cover_lightly(self):
        build = self.short()
        light = {"id": "flare", "kind": "sprite", "file": "C:/cutroom-fixture/flare.png", "blend": "screen",
                 "size": [700, 700], "start_ms": 0, "duration_ms": 3000, "transform": {"x": 540, "y": 900}}
        clip = overlay(build, 0, 3000, [light])
        self.assertEqual(craft_checks.drawn_boxes(build.project, clip), [(0, ())])
        sparkles = card(build, 5000, 3000, [({"kind": "particles", "x": -540, "y": 0, "width": 2160,
                                               "height": 3840}, [])])
        known = craft_checks.facts(build.project)
        flows = {item.clip.id: item.flow for item in known.items}
        self.assertEqual(flows, {clip.id: True, sparkles.id: True})
        self.assertEqual(craft_checks.measure(build.project)["area"], 0.0)

    def test_a_card_is_measured_by_its_layers_and_their_moves(self):
        build = self.short()
        slide = keyed(x=[(0, -1000), (600, 0)], opacity=[(0, 0), (200, 1)])
        lower = card(build, 1000, 4000, [(BAND, [slide]), (BAND_TEXT, [])])
        frames = craft_checks.drawn_boxes(build.project, lower)
        self.assertEqual(frames[0], (1000, ((140.0, 1540.0, 800.0, 120.0),)), "The band is still see-through")
        self.assertEqual(craft_checks.facts(build.project).items[0].box, (100.0, 1500.0, 880.0, 200.0),
                         "Settled: the band, not the card's 1080 x 1920 frame (nor a default box)")
        self.assertAlmostEqual(craft_checks.measure(build.project)["area"], 880 * 200 / (1080 * 1920), delta=0.001)
        small = self.short()
        half = keyed(scale=[(0, 0.5)])
        clip = card(small, 0, 3000, [(BAND, [])])
        clip.effects.append(half)
        self.assertEqual(craft_checks.drawn_boxes(small.project, clip), [(0, ((320.0, 1230.0, 440.0, 100.0),))],
                         "The card clip's own Transform (half size round the middle) moves its layers")

    def test_different_card_layouts_are_not_the_same_layout(self):
        build = self.short()
        for index in range(4):
            layout = [(TOP, []), (TOP_TEXT, [])] if index % 2 == 0 else [(BAND, []), (BAND_TEXT, [])]
            card(build, index * 5000, 3000, layout)
        self.assertEqual(found(build.project, "repeated_layout", {"video_type": "life"}), [],
                         "A title at the top and a lower third take turns")
        same = self.short()
        for index, words in enumerate(("One", "Two words here", "Three")):
            text = {**BAND_TEXT, "text": words, "x": 140 + 60 * index, "width": 800 - 120 * index}
            card(same, index * 5000, 3000, [(BAND, []), (text, [])])
        repeated = found(same.project, "repeated_layout", {"video_type": "life"})
        self.assertEqual([item.measured for item in repeated], [3],
                         "The same lower third three times, with other words, is the same layout")

    def test_a_layer_without_a_size_is_measured_from_drawn_frames(self):
        try:
            import overlay_renderer  # noqa: F401 - needs thorvg-python
            import thorvg_python  # noqa: F401
        except ImportError:
            self.skipTest("ThorVG is not installed here")
        self.addCleanup(overlay_renderer.clear_frame_cache)
        layer ={"id": "red", "kind": "shape", "shape": "rect", "width": 20, "height": 10, "fill": "#FF0000",
                 "start_ms": 0, "duration_ms": 1000, "transform": {"x": 30, "y": 20}}
        plan = {"width": 64, "height": 48, "fps": [30, 1], "duration_ms": 1000, "layers": [layer]}
        self.assertEqual(craft_checks.rendered_boxes(plan, [100, 500]), [(20.0, 15.0, 20.0, 10.0)] * 2)
        build = Build(64, 48)
        clip = overlay(build, 0, 1000, [layer])
        with mock.patch.dict(craft_checks._DRAWN, clear=True), \
                mock.patch.object(craft_checks, "_layer_box", side_effect=ValueError("no size")), \
                mock.patch.object(craft_checks, "_on_qt_thread", return_value=True):
            self.assertEqual(craft_checks.drawn_boxes(build.project, clip), [(0, ((20.0, 15.0, 20.0, 10.0),))])
            with mock.patch.object(craft_checks, "rendered_boxes", side_effect=RuntimeError("cannot draw")):
                craft_checks._DRAWN.clear()
                self.assertEqual(craft_checks.drawn_boxes(build.project, clip), [(0, ((0.0, 0.0, 64.0, 48.0),))],
                                 "Not drawable either: the whole frame, as before")


class SpeedAndCriticTests(unittest.TestCase):
    def big(self):
        build = Build()
        # A real talk's rhythm: words 300 ms long, 150 ms apart, a 700 ms pause after every eighth word.
        words, at = [], 0
        while at < 3_000_000:
            for _ in range(8):
                words.append([at, at + 300, "word"])
                at += 450
            at += 550
        talk = build.source("talk", words=words)
        for index in range(1000):
            build.clip(talk, index * 2500, 2500, in_ms=index * 3000)
        for index in range(150):
            build.graphic(index * 16000, 3000, text=f"Title number {index}", font_family="Noto Sans")
        for index in range(50):
            build.graphic(index * 50000, 4000, track="c", text="a caption of some words")
        self.assertEqual(len(build.project.clips), 1200)
        return build.project

    def test_t0_checks_run_in_milliseconds_on_1200_clips(self):
        project = self.big()
        rules = [Rule.from_dict(item) for item in STARTER if item["area"] == "Craft"
                 and item["action"]["check"] != "weak_shot"]
        rules_engine.findings(project, rules, {"craft_review": True})  # Imports, caches.
        times = []
        for _ in range(5):
            started = time.perf_counter()
            rules_engine.findings(project, rules, {"craft_review": True})
            times.append(time.perf_counter() - started)
        best = min(times) * 1000
        print(f"\nCraft T0 checks, 1 200 clips, all {len(rules)} rules: best {best:.1f} ms of 5 "
              f"(median {sorted(times)[2] * 1000:.1f} ms)")
        # Measured 37 ms (best of 5) on the i7-9750H with other tests running, 15 Nov 2026; 4x room for a busy PC.
        self.assertLess(best, 150.0, "T0 checks run after every look: milliseconds, not seconds")

    def test_the_critic_counts_only_what_a_plan_made_worse(self):
        build = Build()
        build.clip(build.source("talk", words=words_every(0, 60000)), 0, 60000)
        rules = [Rule.from_dict(item) for item in STARTER]
        original = build.project
        busy = Build()
        busy.project.sources = list(original.sources)
        busy.project.clips = list(original.clips)
        for index in range(3):
            busy.graphic(1000, 4000, text=f"T{index}", y=100 + 200 * index)
        import agent_runtime
        ctx = agent_runtime.Context(rules=rules)
        problems = agent_runtime.critic(original, busy.project, ctx, {"before": original})
        craft = [item for item in problems if item.rule_id.startswith("starter.craft.")]
        self.assertEqual([item.rule_id for item in craft], ["starter.craft.overlay_load"],
                         "The long static picture was there before the plan: only the pile-up is new")


class TuningTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom-craft-")
        self.folder = Path(self.temporary.name) / "vidu"
        self.log = craft_checks.CraftLog(self.folder)
        self.rules = [Rule.from_dict(item) for item in STARTER]

    def tearDown(self):
        self.temporary.cleanup()

    def talk(self, length_ms):
        build = Build()
        build.clip(build.source("talk", words=words_every(0, length_ms)), 0, length_ms)
        return build.project

    def test_exports_move_a_threshold_at_most_20_percent_and_only_after_10_decisions(self):
        for _ in range(9):
            self.log.record_export(self.talk(45000))
        self.assertEqual(craft_checks.propose(self.log, self.rules), [], "Nine decisions are not enough")
        self.log.record_export(self.talk(45000))
        proposals = {(item["check"], item["key"]): item for item in craft_checks.propose(self.log, self.rules)}
        static = proposals[("long_static", "max_ms_talk")]
        self.assertEqual((static["old"], static["new"], static["count"]), (30000, 36000, 10))
        self.assertIn("30.0 s -> 36.0 s", static["sentence"])
        self.assertEqual(static["rule"]["action"]["max_ms_talk"], 36000)
        self.assertEqual(static["rule"]["action"]["max_ms_short"], 2000, "Other video types keep their value")

    def test_a_proposal_goes_through_the_rules_inbox_and_wins_by_precedence(self):
        from vidu_suggestions import Suggestions
        from rules_engine import RuleStore
        from vidu_memory import MemoryStore
        store = RuleStore(self.folder)
        suggestions = Suggestions(self.folder, None, store, MemoryStore(self.folder))
        for _ in range(10):
            self.log.record_export(self.talk(45000))
        cards = craft_checks.tune(self.folder, store.effective(aspect="landscape"), suggestions)
        card = next(card for card in cards if card.id.startswith("craft:long_static:talk:max_ms_talk"))
        self.assertIn(card.id, [item.id for item in suggestions.all()], "Waiting in the inbox, not applied")
        self.assertEqual(store.get("starter.craft.long_static").action["max_ms_talk"], 30000)
        again = craft_checks.tune(self.folder, store.effective(aspect="landscape"), suggestions)
        self.assertNotIn(card.id, [item.id for item in again], "A waiting card is not offered twice")
        rule = suggestions.approve(card)
        chosen = [item for item in store.effective(aspect="landscape") if item.action.get("check") == "long_static"]
        self.assertEqual([item.id for item in chosen], [rule.id], "The approved value wins over the starter rule")
        self.assertEqual(rules_engine.findings(self.talk(33000), chosen, {}), [])
        other = next(item for item in suggestions.all() if item.id.startswith("craft:"))
        suggestions.reject(other)
        offered = craft_checks.tune(self.folder, [Rule.from_dict(item) for item in STARTER], suggestions)
        self.assertNotIn(other.id, [item.id for item in offered], "A rejected card is not offered again")

    def test_a_check_he_disagrees_with_becomes_advisory_for_that_type(self):
        project = self.talk(60000)
        finding = found(project, "long_static")[0]
        for index in range(20):
            self.log.record_finding(finding, self.rules, project, accepted=index < 5)
        proposals = [item for item in craft_checks.propose(self.log, self.rules) if item["key"] == "advisory"]
        self.assertEqual([(item["check"], item["new"]) for item in proposals], [("long_static", ["talk"])])
        advisory_rule = Rule.from_dict({**proposals[0]["rule"], "id": "x"})
        self.assertEqual(rules_engine.findings(project, [advisory_rule], {}), [], "Advisory: review only")
        self.assertEqual(len(rules_engine.findings(project, [advisory_rule], {"craft_review": True})), 1)


class HelperTests(unittest.TestCase):
    def test_prompt_line_and_no_regression(self):
        build = Build()
        build.clip(build.source("talk", words=words_every(0, 60000)), 0, 60000)
        rules = [Rule.from_dict(item) for item in STARTER]
        line = craft_checks.prompt_line(build.project, rules)
        self.assertIn("Craft targets for a talk", line)
        self.assertIn("no silence over 1.5 s", line)
        before = deepcopy(build.project)
        build.graphic(1000, 4000, text="One")
        build.graphic(1000, 4000, text="Two", y=300)
        build.graphic(1000, 4000, text="Three", y=600)
        ok, why = craft_checks.no_regression(before, build.project, rules)
        self.assertFalse(ok)
        self.assertIn("craft score", why)
        self.assertEqual(craft_checks.no_regression(before, before, rules), (True, ""))


if __name__ == "__main__":
    unittest.main()
