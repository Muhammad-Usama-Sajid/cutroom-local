"""Vidu's rules engine (order of work step 10, Phase A; owner's Build Addendum r3 sections 12.4 and 12.5): the store
(starter rules, versions, rollback, delete and restore, an edited starter rule survives a restart), precedence and
conflicts, what the model is told, every check of the validator and the critic on synthetic projects, and the fixes
Cutroom adds by itself (the Brand Kit after a Short's hook, one fade step, ducking)."""

import os
from pathlib import Path
import tempfile
import unittest
import uuid

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import rules_engine
from effects import Graphic
from project import Editor, Project, Source
from rules_engine import Finding, Rule, RuleError, RuleStore, STARTER, STARTER_IDS


def _source(source_id, name, media_type, duration_ms, video, audio, **fields):
    return Source(source_id, f"C:/cutroom-fixture/{name}", name, media_type, duration_ms, video, audio, **fields)


def talk_project(*, vertical: bool = False, words=None, protected=None, fps: int = 30):
    """(editor, talk source id): a talk video on the sequence; words and protected ranges on its source."""
    editor = Editor(Project.new("Talk"))
    if vertical:
        editor.set_sequence_settings(width=1080, height=1920, fps=fps)
    else:
        editor.set_sequence_settings(width=1920, height=1080, fps=fps)
    talk = _source("src-talk", "talk.mp4", "Video", 60000, True, True, width=1920, height=1080, fps=30.0)
    talk.transcript_words = [list(item) for item in (words or [])]
    talk.protected_ranges = [list(item) for item in (protected or [])]
    return editor, editor.add_source(talk)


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


class RuleStoreTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom-rules-")
        self.store = RuleStore(Path(self.temporary.name) / "vidu")

    def tearDown(self):
        self.temporary.cleanup()

    def test_starter_rules_are_there_and_an_edited_one_survives_a_restart(self):
        rules = self.store.rules()
        self.assertEqual([rule.id for rule in rules], list(STARTER_IDS))
        self.assertTrue(all(rule.source == "starter" and rule.active and rule.version == 1 for rule in rules))
        updated = self.store.update("starter.captions.reading_speed",
                                    {"action": {"check": "caption_reading_speed", "max_cps": 15.0}})
        self.assertEqual((updated.version, updated.action["max_cps"]), (2, 15.0))
        again = RuleStore(self.store.folder)  # A restart: the file is read again, starter defaults do not win.
        self.assertEqual(again.get("starter.captions.reading_speed").action["max_cps"], 15.0)
        self.assertEqual(len(again.rules()), len(STARTER), "No starter rule is added twice")
        history = again.history("starter.captions.reading_speed")
        self.assertEqual([rule.version for rule in history], [1])
        self.assertEqual(history[0].action, {"check": "caption_reading_speed"}, "The starter's own form (question 57)")
        self.assertIs(again.update("starter.captions.reading_speed", {}).version, 2, "No change: no new version")

    def test_a_starter_rule_never_edited_takes_todays_words_an_edited_one_keeps_the_owners(self):
        """Question 57: the owner's rules file from before 14 November holds the reading-speed starter with 17 a
        second; untouched (version 1), it now follows the one caption speed rule. An edited starter keeps his."""
        import json
        self.store.rules()  # Writes today's file.
        data = json.loads(self.store.path.read_text(encoding="utf-8"))
        for item in data["rules"]:
            if item["id"] == "starter.captions.reading_speed":
                item.update(description="At most 17 characters per second.",
                            action={"check": "caption_reading_speed", "max_cps": 17.0})
            elif item["id"] == "starter.captions.line_length":
                item.update(version=2, action={**item["action"], "max_chars": 30})
        self.store.path.write_text(json.dumps(data), encoding="utf-8")
        again = RuleStore(self.store.folder)
        speed = again.get("starter.captions.reading_speed")
        self.assertEqual(speed.action, {"check": "caption_reading_speed"})
        self.assertIn("20 characters a second", speed.description)
        self.assertEqual(again.get("starter.captions.line_length").action["max_chars"], 30, "The owner's edit stays")
        saved = json.loads(self.store.path.read_text(encoding="utf-8"))
        self.assertNotIn("max_cps", next(item for item in saved["rules"]
                                         if item["id"] == "starter.captions.reading_speed")["action"])

    def test_rollback_disable_delete_and_restore(self):
        self.store.update("starter.cutting.pauses", {"action": {"setting": "cutting.pause_min_ms", "value": 500}})
        self.store.update("starter.cutting.pauses", {"action": {"setting": "cutting.pause_min_ms", "value": 900}})
        rolled = self.store.rollback("starter.cutting.pauses", 2)
        self.assertEqual((rolled.version, rolled.action["value"]), (4, 500), "Rollback is a new version")
        self.assertEqual([rule.version for rule in self.store.history("starter.cutting.pauses")], [1, 2, 3])
        with self.assertRaises(RuleError):
            self.store.rollback("starter.cutting.pauses", 9)
        off = self.store.set_status("starter.religious.no_music", "disabled")
        self.assertFalse(off.active)
        self.assertNotIn("starter.religious.no_music", [rule.id for rule in self.store.effective()])
        deleted = self.store.delete("starter.brand.kit")
        self.assertEqual(deleted.id, "starter.brand.kit")
        self.assertNotIn("starter.brand.kit", [rule.id for rule in RuleStore(self.store.folder).rules()],
                         "A deleted starter rule stays deleted after a restart")
        self.assertEqual([rule.id for rule in self.store.deleted()], ["starter.brand.kit"])
        self.assertEqual(self.store.restore("starter.brand.kit").id, "starter.brand.kit")
        self.assertIn("starter.brand.kit", [rule.id for rule in self.store.rules()])
        with self.assertRaises(RuleError):
            self.store.delete("no-such-rule")

    def test_the_owners_rules_are_validated_and_counted(self):
        rule = self.store.create({"id": "", "name": "Short pauses", "description": "From half a second.",
                                  "kind": "preference", "action": {"setting": "cutting.pause_min_ms", "value": 500}})
        self.assertTrue(rule.id.startswith("rule-"))
        self.assertEqual((rule.source, rule.version, rule.stats["used"]), ("owner", 1, 0))
        for bad in ({"name": "", "kind": "preference"}, {"name": "x", "kind": "wish"},
                    {"name": "x", "kind": "limit", "action": {"check": "no_such_check"}},
                    {"name": "x", "kind": "threshold", "action": {"check": "caption_lines", "max_chars": -1}},
                    {"name": "x", "kind": "limit", "scope": {"type": "goal"}},
                    {"name": "x", "kind": "limit", "priority": 101}):
            with self.subTest(bad=bad), self.assertRaises(RuleError):
                self.store.create({"id": "", "description": "", **bad})
        with self.assertRaises(RuleError):
            self.store.update(rule.id, {"id": "other"})
        self.store.record_use({rule.id: {"used": 1, "blocked": 2, "found": 0}, "nobody": {"used": 1}})
        self.store.record_use({rule.id: {"used": 1}})
        stats = self.store.get(rule.id).stats
        self.assertEqual((stats["used"], stats["blocked"], stats["found"]), (2, 2, 0))
        self.assertTrue(stats["last"])
        self.assertEqual(self.store.get(rule.id).version, 1, "Statistics make no new version")


class PrecedenceTests(unittest.TestCase):
    def test_conflicts_resolve_by_precedence_then_priority_and_the_model_is_told(self):
        starter = Rule("starter.cutting.pauses", "Pauses", "d", "preference", action={"setting": "cutting.pause_min_ms",
                       "value": 700}, source="starter", updated="2026-01-01 00:00:00")
        owner = Rule("rule-1", "Longer pauses", "d", "preference", action={"setting": "cutting.pause_min_ms",
                     "value": 1000}, source="owner", updated="2026-01-02 00:00:00")
        goal_only = Rule("rule-2", "Shorts pauses", "d", "preference", scope={"type": "goal", "value": "daily_short"},
                         action={"setting": "cutting.pause_min_ms", "value": 400}, source="owner", priority=90,
                         updated="2026-01-03 00:00:00")
        adds = Rule("rule-3", "Always fade", "d", "procedure", action={"add_command": "audio.cut_fades"},
                    source="suggestion", updated="2026-01-04 00:00:00")
        avoids = Rule("rule-4", "Never fade", "d", "limit", action={"avoid_command": "audio.cut_fades"},
                      source="starter", updated="2026-01-05 00:00:00")
        pairs = rules_engine.conflicts([starter, owner, goal_only, adds, avoids])
        self.assertEqual({(winner.id, loser.id) for winner, loser, _reason in pairs},
                         {("rule-1", "starter.cutting.pauses"), ("rule-2", "starter.cutting.pauses"),
                          ("rule-2", "rule-1"), ("rule-3", "rule-4")})
        effective = rules_engine.effective([starter, owner, goal_only, adds, avoids], goal="clean_talk")
        self.assertEqual({rule.id for rule in effective}, {"rule-1", "rule-3"}, "Losers and other goals left out")
        self.assertEqual(rules_engine.setting(effective, "cutting.pause_min_ms", 700)[0], 1000)
        shorts = rules_engine.effective([starter, owner, goal_only], goal="daily_short")
        self.assertEqual(rules_engine.setting(shorts, "cutting.pause_min_ms", 700)[0], 400,
                         "Higher priority wins between two owner rules")
        text = rules_engine.prompt_text(effective)
        self.assertIn("[rule-1] Longer pauses: d (value=1000)", text)
        vision = rule_for("faces")
        self.assertEqual(rules_engine.prompt_text([vision]), "", "Rules that need vision are not promised yet")
        self.assertEqual(rules_engine.avoided_commands([avoids]), {"audio.cut_fades": avoids})

    def test_rules_with_an_aspect_condition_apply_to_that_shape_only(self):
        rules = [Rule.from_dict(item) for item in STARTER]
        landscape = {rule.id for rule in rules_engine.effective(rules, aspect="landscape")}
        vertical = {rule.id for rule in rules_engine.effective(rules, aspect="vertical")}
        self.assertNotIn("starter.shorts.hook", landscape)
        self.assertIn("starter.shorts.hook", vertical)
        self.assertIn("starter.shorts.safe_zones", vertical)


class CaptionCheckTests(unittest.TestCase):
    def caption(self, editor, track, start, duration, text, **fields):
        return editor.add_graphic(Graphic(kind="text", text=text, **fields), track, start, duration, name="Caption")

    def test_line_length_reading_speed_and_duration(self):
        editor, _talk = talk_project()
        track = caption_track(editor)
        three = self.caption(editor, track, 0, 2000, "one\ntwo\nthree")
        long_line = self.caption(editor, track, 2000, 5000, "a" * 50 + "\nshort")  # 11 cps: not fast
        one_line = self.caption(editor, track, 7000, 3000, "b" * 50)  # 16.7 cps: allowed
        fast = self.caption(editor, track, 10000, 2000, "c" * 60)  # 30 cps
        short = self.caption(editor, track, 12000, 500, "hi")
        long = self.caption(editor, track, 13000, 8000, "hello there")
        project = editor.project
        lines = {finding.key for finding in found(project, rule_for("caption_lines"))}
        self.assertEqual(lines, {f"lines:{three}", f"line:{long_line}"},
                         "A single long line is allowed; 3 lines and a long line of two are not")
        self.assertNotIn(f"lines:{one_line}", lines)
        speed = found(project, rule_for("caption_reading_speed"))
        self.assertEqual({finding.key for finding in speed}, {f"cps:{fast}"})
        self.assertIn("30 characters per second", speed[0].text)
        duration = {finding.key for finding in found(project, rule_for("caption_duration"))}
        self.assertEqual(duration, {f"short:{short}", f"long:{long}"})
        title = editor.add_graphic(Graphic(kind="text", text="x\ny\nz\nw"), "v2", 20000, 400, name="Title")
        keys = {finding.key for finding in found(editor.project, rule_for("caption_lines"))
                + found(editor.project, rule_for("caption_duration"))}
        self.assertFalse({key for key in keys if title in key}, "Titles are not captions")

    def test_a_caption_ending_at_a_cut_ends_two_frames_before_it(self):
        editor, talk = talk_project()
        editor.add_clip(talk, "v1", start_ms=0, in_ms=0, duration_ms=5000)
        editor.add_clip(talk, "v1", start_ms=5000, in_ms=20000, duration_ms=5000)
        track = caption_track(editor)
        at_cut = self.caption(editor, track, 3000, 2000, "ends at the cut")
        after = self.caption(editor, track, 5000, 2000, "starts at the cut")
        early = self.caption(editor, track, 7000, 800, "ends well before the next")
        gap = self.caption(editor, track, 8000, 2000 - 67, "ends two frames before 10 s")
        editor.add_clip(talk, "v1", start_ms=10000, in_ms=30000, duration_ms=5000)
        keys = {finding.key for finding in found(editor.project, rule_for("caption_cut_gap"))}
        self.assertEqual(keys, {f"gap:{at_cut}:5000"}, (after, early, gap))
        # A motion graphics render (engine.render_layer: a transparent video on a "Motion graphics" track) is no
        # shot of the picture (the first natural b1v03 edit of IMG_7188, 17 Nov 2026: four pieces were refused).
        import engines
        from project import Source, Track
        render = editor.add_source(Source(uuid.uuid4().hex, "MediaCard.mov", "Motion (Remotion): MediaCard",
                                          "Video", 2200, True, False, 1080, 1920, 30.0))
        motion = Track(uuid.uuid4().hex, engines.TRACK_NAME, "Video")
        editor.project.tracks.append(motion)
        editor.add_clip(render, motion.id, start_ms=3000 + 2000, in_ms=0, duration_ms=1500)
        editor.add_clip(render, motion.id, start_ms=7800, in_ms=0, duration_ms=200)
        keys = {finding.key for finding in found(editor.project, rule_for("caption_cut_gap"))}
        self.assertEqual(keys, {f"gap:{at_cut}:5000"}, "the renders' starts and ends are no cuts")
        # Nor the speaker's cut-out above a piece (text_behind: a silent copy of his clip, trimmed to the piece):
        # the same picture goes on under it (the fifth natural b1v03 edit, 17 Nov 2026: every piece was refused).
        import text_behind
        layer = Track(uuid.uuid4().hex, text_behind.TRACK_NAME, "Video")
        editor.project.tracks.append(layer)
        cutout = editor.add_clip(talk, layer.id, start_ms=5600, in_ms=20600, duration_ms=1300)
        editor.project.clip(cutout).sound = False
        keys = {finding.key for finding in found(editor.project, rule_for("caption_cut_gap"))}
        self.assertEqual(keys, {f"gap:{at_cut}:5000"}, "the cut-out's edges are no cuts")
        self.assertEqual(rules_engine._cuts(editor.project), [5000, 10000])

    def test_names_and_honorifics_stay_whole(self):
        editor, _talk = talk_project()
        track = caption_track(editor)
        broken = self.caption(editor, track, 0, 2000, "We met Muhammad\nAli Jinnah today")
        whole = self.caption(editor, track, 2000, 2000, "Muhammad Ali Jinnah\nspoke")
        first = self.caption(editor, track, 4000, 2000, "then came Muhammad")
        second = self.caption(editor, track, 6000, 2000, "Ali Jinnah again")
        honorific = self.caption(editor, track, 8000, 2000, "the Prophet\nﷺ said")
        fine = self.caption(editor, track, 10000, 2000, "the Prophet ﷺ said\nthis")
        breaks = {finding.key for finding in found(editor.project, rule_for("caption_breaks"),
                                                    {"names": ["Muhammad Ali Jinnah", "Solo"]})}
        self.assertEqual(breaks, {f"break:{broken}:muhammad ali jinnah", f"break:{second}:muhammad ali jinnah"},
                         (whole, first))
        self.assertEqual(found(editor.project, rule_for("caption_breaks"), {}), [], "No names known: nothing to say")
        honorifics = {finding.key.split(":")[1] for finding in found(editor.project, rule_for("honorifics"))}
        self.assertEqual(honorifics, {honorific}, fine)

    def test_safe_zones_apply_to_vertical_videos_only(self):
        for vertical in (True, False):
            editor, _talk = talk_project(vertical=vertical)
            track = caption_track(editor)
            low = self.caption(editor, track, 0, 2000, "bottom", x=100, y=1700, width=800, height=200)
            right = self.caption(editor, track, 2000, 2000, "right edge", x=900, y=800, width=170, height=100)
            self.caption(editor, track, 4000, 2000, "safe", x=100, y=800, width=800, height=200)
            keys = {finding.key for finding in found(editor.project, rule_for("safe_zones"))}
            self.assertEqual(keys, {f"zone:{low}", f"zone:{right}"} if vertical else set(), vertical)


class CuttingAndAudioCheckTests(unittest.TestCase):
    def test_cuts_never_fall_inside_a_word_and_keep_a_handle(self):
        words = [[1000, 1500, "salam"], [1600, 2000, "alaikum"], [3000, 3400, "friends"]]
        editor, talk = talk_project(words=words)
        inside = editor.add_clip(talk, "v1", start_ms=0, in_ms=1200, duration_ms=1500)  # Out at 2700: clear.
        close = editor.add_clip(talk, "v1", start_ms=2000, in_ms=1550, duration_ms=2000)
        editor.add_clip(talk, "v1", start_ms=4000, in_ms=10000, duration_ms=2000)  # No words near: fine.
        tail = editor.add_clip(talk, "v1", start_ms=6000, in_ms=0, duration_ms=1700)  # Out at 1700, inside "alaikum".
        results = found(editor.project, rule_for("cut_inside_word"))
        keys = {finding.key: finding for finding in results}
        self.assertIn(f"word:{inside}:in:1000", keys)
        self.assertEqual(keys[f"word:{inside}:in:1000"].kind, "limit")
        self.assertIn(f"handle:{close}:in:1600", keys)
        self.assertEqual(keys[f"handle:{close}:in:1600"].kind, "threshold")
        self.assertIn("50 ms", keys[f"handle:{close}:in:1600"].text)
        self.assertIn(f"word:{tail}:out:1600", keys)
        self.assertEqual(len(keys), 3, sorted(keys))
        # The speaker's cut-out above a piece starts and ends anywhere: it is a layer, not a cut (17 Nov 2026).
        import text_behind
        from project import Track
        layer = Track(uuid.uuid4().hex, text_behind.TRACK_NAME, "Video")
        editor.project.tracks.append(layer)
        editor.add_clip(talk, layer.id, start_ms=0, in_ms=1300, duration_ms=500)
        self.assertEqual(len(found(editor.project, rule_for("cut_inside_word"))), 3)

    def test_respect_words_shrinks_pauses_to_keep_words_and_handles(self):
        words = [[900, 1100, "a"], [2900, 3100, "b"], [5000, 5200, "c"]]
        kept = rules_engine.respect_words([(1000, 3000), (3300, 4900), (5100, 5150)], words, 150)
        self.assertEqual(kept, [(1250, 2750), (3300, 4850)], "The tiny third range disappears")

    def test_separated_sound_must_stay_in_sync(self):
        editor, talk = talk_project()
        picture = editor.add_clip(talk, "v1", start_ms=0, in_ms=0, duration_ms=5000)
        sound = editor.add_clip(talk, "a1", start_ms=100, in_ms=0, duration_ms=5000)
        project = editor.project
        project.clip(picture).sound = False  # Separated: its own sound is off, the audio clip carries it.
        keys = {finding.key for finding in found(project, rule_for("linked_in_sync"))}
        self.assertEqual(keys, {f"sync:{picture}:{sound}"})
        project.clip(sound).start_ms = 0
        self.assertEqual(found(project, rule_for("linked_in_sync")), [])

    def test_protected_ranges_get_no_zoom_and_no_music(self):
        editor, talk = talk_project(protected=[[2000, 4000]])
        clip = editor.add_clip(talk, "v1", start_ms=0, in_ms=0, duration_ms=10000)
        music = editor.add_source(_source("src-music", "music.mp3", "Audio", 60000, False, True))
        under = editor.add_clip(music, "a1", start_ms=0, in_ms=0, duration_ms=3000)
        editor.add_clip(music, "a2", start_ms=4000, in_ms=0, duration_ms=3000)  # After the range: fine.
        self.assertEqual(found(editor.project, rule_for("protected_zoom")), [])
        effect = editor.add_effect(clip, "transform")
        editor.update_effect(clip, effect, {"scale": 1.5})
        self.assertEqual({finding.key for finding in found(editor.project, rule_for("protected_zoom"))},
                         {f"zoom:{clip}:2000"})
        editor.update_effect(clip, effect, {"scale": 1.0})
        editor.set_keyframe(clip, effect, "scale", 0, 1.0)
        editor.set_keyframe(clip, effect, "scale", 5000, 1.4)  # 1.16 at 2 s: a zoom inside the range.
        self.assertEqual(len(found(editor.project, rule_for("protected_zoom"))), 1)
        self.assertEqual({finding.key for finding in found(editor.project, rule_for("protected_music"))},
                         {f"music:{under}:2000"})

    def test_fades_at_audio_cuts_and_music_ducked_under_speech(self):
        editor, talk = talk_project(words=[[0, 500, "hello"]])
        first = editor.add_clip(talk, "v1", start_ms=0, in_ms=0, duration_ms=5000)
        second = editor.add_clip(talk, "v1", start_ms=5000, in_ms=20000, duration_ms=5000)
        music = editor.add_source(_source("src-music", "music.mp3", "Audio", 60000, False, True))
        editor.add_clip(music, "a1", start_ms=0, in_ms=0, duration_ms=10000)
        rule = rule_for("audio_fades")
        keys = {finding.key for finding in found(editor.project, rule)}
        self.assertEqual(keys, {f"fade:{first}:{second}", "duck:a1"})
        self.assertEqual(editor.fade_audio_cuts(10), 1)
        editor.set_track_state("a1", duck_under="v1", duck_ratio=6.0)
        self.assertEqual(found(editor.project, rule), [])
        revision = editor.revision
        self.assertEqual(editor.fade_audio_cuts(10), 0, "Every cut already has a fade: a quiet no-op (Vidu's own fix step "
                         "must not fail an apply when the owner unticked the cut it was made for)")
        self.assertEqual(editor.revision, revision, "No history step for a no-op")

    def test_loudness_needs_a_measurement_and_judges_target_and_peak(self):
        editor, talk = talk_project()
        editor.add_clip(talk, "v1", start_ms=0, in_ms=0, duration_ms=5000)
        rule = rule_for("loudness")
        self.assertEqual(found(editor.project, rule, {}), [], "Nothing measured: nothing claimed")
        self.assertEqual(found(editor.project, rule, {"measure_loudness": lambda p: None}), [])
        loud = found(editor.project, rule, {"measure_loudness": lambda p: (-20.0, -2.0)})
        self.assertEqual([finding.key for finding in loud], ["lufs"])
        peak = found(editor.project, rule, {"measure_loudness": lambda p: (-14.3, 0.4)})
        self.assertEqual([finding.key for finding in peak], ["true-peak"])
        self.assertEqual(found(editor.project, rule, {"measure_loudness": lambda p: (-14.6, -1.0)}), [])
        self.assertEqual(rules_engine.findings(editor.project, [rule], {"measure_loudness": lambda p: (-30.0, 0.0)},
                                              cheap_only=True), [], "The validator skips measurements")

    def test_a_mix_off_the_target_is_brought_to_it_by_cutroom_itself(self):
        # The natural edits of IMG_7188 (17 Nov 2026): "Vidu could not fix: The mix measures -16.4 LUFS".
        editor, talk = talk_project()
        editor.add_clip(talk, "v1", start_ms=0, in_ms=0, duration_ms=5000)
        rule = rule_for("loudness")
        quiet = found(editor.project, rule, {"measure_loudness": lambda p: (-16.4, -4.0)})
        steps = rules_engine.fixes(editor.project, quiet, [rule], {})
        self.assertEqual([(step["cmd"], step["args"]) for step in steps],
                         [("audio.normalize_loudness", {"measured_lufs": -16.4, "target_lufs": -14.0})])
        peak = found(editor.project, rule, {"measure_loudness": lambda p: (-14.3, 0.4)})
        self.assertEqual(rules_engine.fixes(editor.project, peak, [rule], {}), [], "a peak alone: no gain change")


class BrandAndFixTests(unittest.TestCase):
    KIT = {"id": "kit-1", "intro": {"16:9": {"path": "C:/kit/intro-wide.mp4"}, "9:16": {"path": "C:/kit/intro-tall.mp4"}},
           "outro": {"16:9": {"path": "C:/kit/outro-wide.mp4"}},
           "logos": {"primary": {"path": "C:/kit/logo.png"}}, "watermark": {"logo": "primary"}}

    def test_the_brand_kit_rule_finds_what_is_missing_and_fixes_add_the_steps_in_order(self):
        editor, talk = talk_project(words=[[0, 500, "hi"]])
        first = editor.add_clip(talk, "v1", start_ms=0, in_ms=0, duration_ms=5000)
        editor.add_clip(talk, "v1", start_ms=5000, in_ms=20000, duration_ms=5000)
        music = editor.add_source(_source("src-music", "music.mp3", "Audio", 60000, False, True))
        editor.add_clip(music, "a1", start_ms=0, in_ms=0, duration_ms=10000)
        rules = [rule_for("brand_kit"), rule_for("audio_fades"), rule_for("shorts_hook")]
        findings = rules_engine.findings(editor.project, rules, {"brand_kit": self.KIT})
        self.assertEqual({finding.key for finding in findings},
                         {"brand:intro", "brand:outro", "brand:watermark", f"fade:{first}:{[c.id for c in editor.project.clips][1]}",
                          "duck:a1"})
        fixes = rules_engine.fixes(editor.project, findings, rules)
        self.assertEqual([item["cmd"] for item in fixes],
                         ["brand.insert_intro", "brand.insert_outro", "brand.watermark", "audio.cut_fades",
                          "track.state"])
        self.assertEqual(fixes[0]["args"], {"kit": "@brand_kit"})
        self.assertEqual(fixes[3]["args"], {"fade_ms": 10})
        self.assertEqual(fixes[4]["args"], {"track_id": "a1", "duck_under": "v1", "duck_ratio": 6.0})
        self.assertTrue(all(item["rule_id"] and item["reason"] for item in fixes))
        intro = editor.add_source(_source("src-intro", "intro-wide.mp4", "Video", 3000, True, True))
        editor.project.sources[-1].path = "C:/kit/intro-wide.mp4"
        editor.add_clip(intro, "v2", start_ms=0, in_ms=0, duration_ms=3000)
        keys = {finding.key for finding in rules_engine.findings(editor.project, [rule_for("brand_kit")],
                                                                 {"brand_kit": self.KIT})}
        self.assertEqual(keys, {"brand:outro", "brand:watermark"}, "The intro is in the sequence now")
        self.assertEqual(rules_engine.findings(editor.project, [rule_for("brand_kit")], {}), [], "No kit: nothing")

    def test_in_a_short_the_intro_comes_after_the_hook(self):
        editor, talk = talk_project(vertical=True)
        editor.add_clip(talk, "v1", start_ms=0, in_ms=0, duration_ms=3500)
        editor.add_clip(talk, "v1", start_ms=3500, in_ms=20000, duration_ms=10000)
        track = caption_track(editor)
        editor.add_graphic(Graphic(kind="text", text="hook"), track, 0, 3200, name="Caption")
        rules = [rule_for("brand_kit"), rule_for("shorts_hook")]
        findings = rules_engine.findings(editor.project, rules, {"brand_kit": self.KIT})
        intro = next(item for item in rules_engine.fixes(editor.project, findings, rules)
                     if item["cmd"] == "brand.insert_intro")
        self.assertEqual(intro["args"], {"kit": "@brand_kit", "at_ms": 3200},
                         "At the first caption end or cut after the 3 s hook, never splitting one")
        self.assertEqual(rules_engine.hook_point(editor.project, 3000, search_ms=100), 3000, "None near: the hook's end")
        # The intro placed at 0 in a Short breaks the hook rule.
        source = editor.add_source(_source("src-intro", "intro-tall.mp4", "Video", 2000, True, True))
        editor.project.sources[-1].path = "C:/kit/intro-tall.mp4"
        early = editor.add_clip(source, "v2", start_ms=0, in_ms=0, duration_ms=2000)
        hook = rules_engine.findings(editor.project, [rule_for("shorts_hook")], {"brand_kit": self.KIT})
        self.assertEqual([finding.key for finding in hook], [f"hook:{early}"])
        short = Editor(Project.new("Tiny"))
        short.set_sequence_settings(width=1080, height=1920, fps=30)
        tiny = short.add_source(_source("src-t", "t.mp4", "Video", 2000, True, True))
        short.add_clip(tiny, "v1", start_ms=0, in_ms=0, duration_ms=2000)
        findings = rules_engine.findings(short.project, rules, {"brand_kit": self.KIT})
        self.assertNotIn("brand.insert_intro", [item["cmd"] for item in rules_engine.fixes(short.project, findings, rules)],
                         "A Short shorter than its hook gets no intro")

    def test_a_broken_check_is_a_finding_not_a_crash(self):
        editor, _talk = talk_project()

        def explode(project, rule, ctx):
            raise RuntimeError("boom")
        rule = Rule("rule-x", "Explodes", "d", "limit", action={"check": "caption_lines"})
        original = rules_engine.CHECKS["caption_lines"]
        rules_engine.CHECKS["caption_lines"] = explode
        try:
            findings = rules_engine.findings(editor.project, [rule], {})
        finally:
            rules_engine.CHECKS["caption_lines"] = original
        self.assertEqual([(f.key, f.kind) for f in findings], [("error:rule-x", "procedure")])
        self.assertIn("boom", findings[0].text)
        self.assertEqual(rules_engine.findings(editor.project, [Rule("r", "off", "d", "limit", status="disabled",
                                                                     action={"check": "caption_lines"})]), [])
        self.assertIsInstance(findings[0], Finding)


# ----------------------------------------------------------------------------- Phase B: the critic's own checks
class Seen:
    """A small stand-in for vision.Observations: the sampled times, faces and graphic boxes there (canvas pixels),
    and how black the picture under each title is."""

    def __init__(self, faces=None, graphics=None, black_under=None, faces_available=True):
        self.faces, self.graphics = dict(faces or {}), dict(graphics or {})
        self.black_under = dict(black_under or {})
        self.faces_available = faces_available
        self.notes = []

    def times(self):
        return sorted(set(self.faces) | set(self.graphics))


def seen_now(project, faces: dict, **fields) -> Seen:
    """What vision would see now: the given faces and the graphic boxes the project has at those times."""
    import vision
    return Seen(faces=faces, graphics={at: vision.graphic_boxes(project, at) for at in faces}, **fields)


def apply(editor, steps) -> None:
    """Run fix steps through the command layer, as the review's Apply does."""
    import command_catalog
    import command_layer
    from command_args import coerce
    command_catalog.install_commands()
    for step in steps:
        spec = command_layer.get(step["cmd"])
        getattr(editor, spec.method)(**coerce(spec, command_layer.validate(spec, step["args"])))


def overlap(first, second) -> float:
    width = min(first[0] + first[2], second[0] + second[2]) - max(first[0], second[0])
    height = min(first[1] + first[3], second[1] + second[3]) - max(first[1], second[1])
    return width * height if width > 0 and height > 0 else 0.0


def box_of(project, clip_id):
    graphic = project.source(project.clip(clip_id).source_id).graphic
    return (graphic.x, graphic.y, graphic.width, graphic.height)


class VisualRuleTests(unittest.TestCase):
    """Phase B (docs/PHASE_B_VISION.md section 3): the new starter rules reach an owner's older rules file, and every
    visual check finds its problem in what vision saw, says once when it cannot look, and has an own fix that the
    same check then no longer finds."""

    def test_the_new_starter_rules_reach_an_older_rules_file_and_keep_the_owners_edits(self):
        import json
        new = ("starter.vision.title_not_on_black", "starter.vision.graphics_do_not_overlap",
               "starter.audio.music_under_speech", "starter.cutting.quotes_whole")
        with tempfile.TemporaryDirectory(prefix="cutroom-rules-") as folder:
            store = RuleStore(Path(folder) / "vidu")
            store.update("starter.captions.reading_speed",
                         {"action": {"check": "caption_reading_speed", "max_cps": 15.0}})
            store.delete("starter.shorts.hook")
            data = json.loads(store.path.read_text(encoding="utf-8"))
            data["rules"] = [item for item in data["rules"] if item["id"] not in new]  # The file before step 14.
            store.path.write_text(json.dumps(data), encoding="utf-8")
            again = RuleStore(store.folder)
            ids = [rule.id for rule in again.rules()]
            self.assertTrue(set(new) <= set(ids), "The update's starter rules are added")
            self.assertEqual(again.get("starter.captions.reading_speed").action["max_cps"], 15.0, "The edit stays")
            self.assertNotIn("starter.shorts.hook", ids, "A deleted starter rule stays deleted")
            self.assertEqual(len(ids), len(set(ids)))
            checks = {again.get(rule_id).action["check"] for rule_id in new}
            self.assertEqual(checks, {"black_under_title", "overlapping_graphics", "music_over_speech", "quote_cut"})

    def test_a_graphic_over_a_face_is_found_and_moved_off_it(self):
        editor, _talk = talk_project()
        title = editor.add_graphic(Graphic(kind="text", text="Welcome", x=820, y=300, width=420, height=120),
                                   "v2", 0, 3000, name="Title")
        captions = caption_track(editor)
        caption = editor.add_graphic(Graphic(kind="text", text="a caption", x=100, y=420, width=1720, height=110),
                                     captions, 4000, 2000, name="Caption")
        face = (860, 220, 320, 420)
        rule = rule_for("faces")
        ctx = {"vision": seen_now(editor.project, {1500: [face], 5000: [face]}), "notes": []}
        found = rules_engine.findings(editor.project, [rule], ctx)
        self.assertEqual({finding.key for finding in found}, {f"face:{title}", f"face:{caption}"})
        steps = rules_engine.fixes(editor.project, found, [rule], ctx)
        self.assertEqual([step["cmd"] for step in steps], ["graphic.update", "graphic.update"])
        self.assertTrue(all(step["rule_id"] == "starter.visual.faces" and "Never cover a face" in step["reason"]
                            for step in steps))
        apply(editor, steps)
        for clip in (title, caption):
            self.assertEqual(overlap(box_of(editor.project, clip), face), 0, clip)
        caption_box = box_of(editor.project, caption)
        self.assertLessEqual(caption_box[1] + caption_box[3], 1080 / 3 + 1, "A caption goes to the top third")
        ctx = {"vision": seen_now(editor.project, {1500: [face], 5000: [face]}), "notes": []}
        self.assertEqual(rules_engine.findings(editor.project, [rule], ctx), [], "Checked again: nothing left")

    def test_a_check_that_cannot_look_says_so_once_and_finds_nothing(self):
        editor, _talk = talk_project()
        editor.add_graphic(Graphic(kind="text", text="Title", x=820, y=300, width=420, height=120), "v2", 0, 3000)
        rules = [rule_for("faces"), rule_for("black_under_title"), rule_for("overlapping_graphics")]
        ctx = {"notes": []}
        self.assertEqual(rules_engine.findings(editor.project, rules, ctx), [])
        self.assertEqual(rules_engine.findings(editor.project, rules, ctx), [])
        self.assertEqual(len(ctx["notes"]), 3, ctx["notes"])
        self.assertTrue(all("was not checked" in note for note in ctx["notes"]))
        blind = {"vision": Seen(faces={1000: []}, faces_available=False), "notes": []}
        self.assertEqual(rules_engine.findings(editor.project, [rule_for("faces")], blind), [])
        self.assertIn("no face model is installed", blind["notes"][0])

    def test_a_moved_graphic_is_moved_again_through_its_transform(self):
        editor, _talk = talk_project()
        title = editor.add_graphic(Graphic(kind="text", text="Moved", x=700, y=200, width=400, height=120), "v2", 0,
                                   3000)
        editor.set_transform_values(title, {"x": 120.0, "y": 100.0})  # Drawn at (820, 300).
        face = (860, 220, 320, 420)
        ctx = {"vision": seen_now(editor.project, {1500: [face]})}
        found = rules_engine.findings(editor.project, [rule_for("faces")], ctx)
        self.assertEqual([finding.key for finding in found], [f"face:{title}"])
        (step,) = rules_engine.fixes(editor.project, found, [rule_for("faces")], ctx)
        self.assertEqual(step["cmd"], "clip.transform")
        apply(editor, [step])
        import vision
        (_clip, moved, _role), = vision.graphic_boxes(editor.project, 1500)
        self.assertEqual(overlap(moved, face), 0)

    def test_two_graphics_covering_each_other_and_the_later_one_moves(self):
        editor, _talk = talk_project()
        first = editor.add_graphic(Graphic(kind="text", text="Chapter", x=100, y=500, width=500, height=120), "v2",
                                   0, 4000)
        upper = editor.add_track("Video")
        later = editor.add_graphic(Graphic(kind="text", text="One", x=300, y=540, width=500, height=120), upper,
                                   1000, 3000)
        panel = editor.add_track("Video")
        editor.add_graphic(Graphic(kind="rectangle", text="", x=1200, y=40, width=600, height=200), panel, 0, 4000)
        editor.add_graphic(Graphic(kind="text", text="On a panel", x=1250, y=80, width=500, height=120),
                           editor.add_track("Video"), 0, 4000)
        rule = rule_for("overlapping_graphics")
        ctx = {"vision": seen_now(editor.project, {2000: []})}
        found = rules_engine.findings(editor.project, [rule], ctx)
        self.assertEqual([finding.key for finding in found], [f"overlap:{first}:{later}"],
                         "A shape panel behind a title is not an overlap")
        (step,) = rules_engine.fixes(editor.project, found, [rule], ctx)
        self.assertEqual((step["cmd"], step["args"]["clip_id"]), ("graphic.update", later))
        apply(editor, [step])
        self.assertEqual(overlap(box_of(editor.project, first), box_of(editor.project, later)), 0)
        again = {"vision": seen_now(editor.project, {2000: []})}
        self.assertEqual(rules_engine.findings(editor.project, [rule], again), [])

    def test_a_title_on_black_moves_to_the_first_picture_after_it(self):
        editor, talk = talk_project()
        editor.add_clip(talk, "v1", start_ms=3000, in_ms=0, duration_ms=8000)
        black = editor.add_graphic(Graphic(kind="text", text="Opening"), "v2", 0, 2500)
        fine = editor.add_graphic(Graphic(kind="text", text="Fine"), "v2", 6000, 2000)
        record = {"role": "title", "start_ms": 0, "end_ms": 2500, "samples": [], "black_fraction": 1.0,
                  "first_bright_ms": 3000}
        seen = Seen(black_under={black: record, fine: {**record, "black_fraction": 0.4, "first_bright_ms": None},
                                 "a-caption": {**record, "role": "caption"}})
        rule = rule_for("black_under_title")
        found = rules_engine.findings(editor.project, [rule], {"vision": seen})
        self.assertEqual([finding.key for finding in found], [f"black:{black}"])
        (step,) = rules_engine.fixes(editor.project, found, [rule], {"vision": seen})
        self.assertEqual((step["cmd"], step["args"]), ("clip.move", {"clip_id": black, "start_ms": 3000}))
        # Another clip where vision's first bright frame is: the next free time whose picture is not black.
        blocker = editor.add_graphic(Graphic(kind="text", text="Busy"), "v2", 2600, 2000)
        lumas = []

        def luma(project, at_ms):
            lumas.append(at_ms)
            return 0.0 if at_ms < 3000 else 90.0
        (step,) = rules_engine.fixes(editor.project, found, [rule], {"vision": seen, "frame_luma": luma})
        self.assertEqual(step["args"]["start_ms"], 8000, "The next free time on its track (after 'Fine') whose "
                         "picture is not black")
        self.assertTrue(lumas)
        editor.remove_clip(blocker, ripple=False)
        self.assertEqual(rules_engine.fixes(editor.project, found, [rule], {"vision": Seen(black_under={
            black: {**record, "first_bright_ms": None}})}), [], "Without a bright frame or a way to look: flagged")

    def test_music_as_loud_as_the_speech_is_ducked_or_turned_down(self):
        editor, talk = talk_project(words=[[500, 900, "one"], [1000, 1600, "two"], [2000, 2600, "three"]])
        editor.add_clip(talk, "v1", start_ms=0, in_ms=0, duration_ms=8000)
        song = editor.add_source(_source("src-music", "music.mp3", "Audio", 60000, False, True))
        loud = editor.add_clip(song, "a1", start_ms=0, in_ms=0, duration_ms=8000)
        voice, tune = [1e-2] * 1200, [1e-1] * 1200   # -20 dB over the words; the music -10 dB.
        levels = {"C:/cutroom-fixture/talk.mp4": voice, "C:/cutroom-fixture/music.mp3": tune}
        ctx = {"sound_envelope": lambda path: levels.get(str(path).replace("\\", "/")), "notes": []}
        rule = rule_for("music_over_speech")
        found = rules_engine.findings(editor.project, [rule], ctx)
        self.assertEqual([finding.key for finding in found], [f"music:{loud}:{editor.project.clips[0].id}"])
        self.assertIn("10 dB louder than the speech", found[0].text)
        steps = rules_engine.fixes(editor.project, found, [rule], ctx)
        self.assertEqual([step["cmd"] for step in steps], ["audio.clip"], "Ducking alone would not be enough")
        self.assertEqual(steps[0]["args"], {"clip_id": loud, "gain_db": -20.0}, "Down by 10 + 10 dB")
        apply(editor, steps)
        self.assertEqual(rules_engine.findings(editor.project, [rule], ctx), [])
        editor.set_clip_audio(loud, gain_db=-13.0)  # -23 dB: 3 dB under the speech, still too close...
        found = rules_engine.findings(editor.project, [rule], ctx)
        self.assertIn("only 3 dB under the speech", found[0].text)
        steps = rules_engine.fixes(editor.project, found, [rule], ctx)
        self.assertEqual([(step["cmd"], step["args"]) for step in steps],
                         [("track.state", {"track_id": "a1", "duck_under": "v1", "duck_ratio": 6.0})],
                         "...and ducking under the speech brings it down enough")
        apply(editor, steps)
        self.assertEqual(rules_engine.findings(editor.project, [rule], ctx), [])
        offline = {"sound_envelope": lambda path: None, "notes": []}
        self.assertEqual(rules_engine.findings(editor.project, [rule], offline), [])
        self.assertIn("could not be measured", offline["notes"][0])

    def test_arabic_quotations_are_found_in_english_and_urdu_talks(self):
        english = [[0, 400, "today"], [500, 900, "we"], [1000, 1400, "بسم"], [1900, 2300, "الله"],
                   [2800, 3200, "الرحمن"], [4000, 4400, "and"], [4500, 4900, "يوم"]]
        _editor, _talk = talk_project(words=english)
        source = _editor.project.source("src-talk")
        self.assertEqual(rules_engine.quotations(source), [(1000, 3200)], "A single Arabic word is not a quotation")
        urdu = [[0, 400, "یہ"], [500, 900, "بات"], [1000, 1400, "إِنَّ"], [1800, 2200, "مع"],
                [2600, 3000, "الْعُسْرِ"], [3500, 3900, "اور"], [4000, 4400, "ہم"]]
        source.transcript_words = urdu
        source.protected_ranges = [[9000, 12000]]
        self.assertEqual(rules_engine.quotations(source), [(1000, 3000), (9000, 12000)],
                         "In an Urdu talk a word either language writes ('مع', 'بات', 'اور') joins a quotation "
                         "between Arabic words, never at its edges; protected ranges count too")

    def test_a_quotation_cut_in_the_middle_comes_back_whole(self):
        words = [[0, 400, "today"], [700, 1100, "بِسْمِ"], [1600, 2000, "اللَّهِ"], [2500, 2900, "الرَّحْمَٰنِ"],
                 [3600, 4000, "and"], [5000, 5400, "then"], [6000, 6400, "end"]]
        editor, talk = talk_project(words=words)
        first = editor.add_clip(talk, "v1", start_ms=0, in_ms=0, duration_ms=1350)  # Out at 1350: mid-quotation.
        second = editor.add_clip(talk, "v1", start_ms=1350, in_ms=4700, duration_ms=2000)
        rule = rule_for("quote_cut")
        found = rules_engine.findings(editor.project, [rule, rule_for("cut_inside_word")], {})
        self.assertEqual([finding.key for finding in found], [f"quote:{first}:out:700"],
                         "Between two words: no word is cut, the quotation is")
        steps = rules_engine.fixes(editor.project, found, [rule, rule_for("cut_inside_word")], {})
        self.assertEqual([(step["cmd"], step["args"]) for step in steps],
                         [("clip.ripple_trim", {"clip_id": first, "new_in": 0, "new_out": 3050})])
        self.assertIn("the cut part of the quotation comes back", steps[0]["reason"])
        apply(editor, steps)
        self.assertEqual(rules_engine.findings(editor.project, [rule, rule_for("cut_inside_word")], {}), [])
        self.assertEqual(editor.project.clip(second).start_ms, 3050, "The rest moves along (ripple)")

    def test_a_cut_inside_a_word_moves_to_the_nearest_gap_and_a_split_is_not_a_cut(self):
        words = [[0, 400, "one"], [600, 1000, "two"], [1200, 1700, "three"], [2400, 2800, "four"],
                 [3500, 3900, "five"]]
        editor, talk = talk_project(words=words)
        first = editor.add_clip(talk, "v1", start_ms=0, in_ms=0, duration_ms=1400)        # Out inside "three".
        second = editor.add_clip(talk, "v1", start_ms=1400, in_ms=2500, duration_ms=3000)  # In inside "four".
        rule = rule_for("cut_inside_word")
        found = rules_engine.findings(editor.project, [rule], {})
        self.assertEqual({finding.key for finding in found}, {f"word:{first}:out:1200", f"word:{second}:in:2400"})
        steps = rules_engine.fixes(editor.project, found, [rule], {})
        self.assertEqual([(step["cmd"], step["args"]["clip_id"]) for step in steps],
                         [("clip.ripple_trim", first), ("clip.ripple_trim", second)])
        self.assertEqual((steps[0]["args"]["new_out"], steps[1]["args"]["new_in"]), (1150, 2250),
                         "The cut moves as a whole to the nearest gaps: after 'two', before 'four'")
        apply(editor, steps)
        self.assertEqual(rules_engine.findings(editor.project, [rule], {}), [])
        split, _talk = talk_project(words=words)
        left = split.add_clip(_talk, "v1", start_ms=0, in_ms=0, duration_ms=1400)
        split.add_clip(_talk, "v1", start_ms=1400, in_ms=1400, duration_ms=2000)
        self.assertEqual(rules_engine.findings(split.project, [rule], {}), [], "A split clip's seamless join is not "
                         "a cut")

    def test_text_in_a_shorts_button_area_moves_out_of_it(self):
        editor, _talk = talk_project(vertical=True)
        track = caption_track(editor)
        low = editor.add_graphic(Graphic(kind="text", text="bottom", x=100, y=1650, width=880, height=160), track, 0,
                                 2000, name="Caption")
        side = editor.add_graphic(Graphic(kind="text", text="side", x=930, y=1200, width=140, height=100), "v2", 0,
                                  2000)
        rule = rule_for("safe_zones")
        found = rules_engine.findings(editor.project, [rule], {})
        steps = rules_engine.fixes(editor.project, found, [rule], {})
        self.assertEqual(sorted(step["args"]["clip_id"] for step in steps), sorted([low, side]))
        apply(editor, steps)
        self.assertEqual(rules_engine.findings(editor.project, [rule], {}), [])
        self.assertEqual(box_of(editor.project, side)[1], 1200, "The side text moves left, the nearest way out")
        self.assertLessEqual(sum(box_of(editor.project, low)[1::2]), 1920 * 0.8, "The caption moves up")

    def test_free_spot_keeps_clear_of_obstacles_and_says_when_there_is_no_room(self):
        project = Project.new("Spot")
        self.assertEqual(rules_engine.free_spot(project, (100, 100, 200, 100), []), (100, 100))
        spot = rules_engine.free_spot(project, (100, 100, 200, 100), [(50, 50, 400, 300)])
        self.assertEqual(overlap((*spot, 200, 100), (50, 50, 400, 300)), 0)
        everything = [(0, 0, project.width, project.height)]
        self.assertIsNone(rules_engine.free_spot(project, (100, 100, 200, 100), everything))


if __name__ == "__main__":
    unittest.main()
