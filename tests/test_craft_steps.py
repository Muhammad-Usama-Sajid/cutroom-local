"""The edit brain's own crafts (fix prompt Phase 4.4, "automatic crafts"; craft_steps.py).

Before it, the edit brain (edit_compile.compile_plan) planned graphics, captions, cuts and framing, but never added
a filler cut, a voice cleanup, a colour correction, a transition, a sound accent or a music / nasheed bed by itself,
although Cutroom has the commands. Now each style's playbook ("crafts") says which crafts it wants, and:
- each craft appears when the style (or the owner's words) asks for it, and not otherwise;
- an Islamic video gets no ordinary music and no sound accent, a nasheed only from the owner's library, nothing over
  recitation, and the bed is never louder than -12 dB under the voice;
- sound accents and transitions keep their density limits;
- every step is an existing command whose arguments pass command_layer.validate and run in a dry run;
- the same project gives the same steps.
No network: the frame measure is a stand-in; the shipped sounds are probed from resources/motion_assets.
"""

import os
from pathlib import Path
import unittest
from unittest import mock
import uuid

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

import auto_plan
import command_catalog
import command_layer
import craft_steps
import edit_brief
import edit_compile
from edit_brief import parse_instruction
from edit_compile import Slot
from project import Editor, Project, Source, clone_data, normalized_path

UM = "um"


def spoken(lines, every_ms=5000):
    """(cues, words) of ``lines`` (lists of words), one line every ``every_ms``: a word 350 ms + 50 ms apart, a filler
    with 250 ms of pause on both sides."""
    cues, words = [], []
    for index, tokens in enumerate(lines):
        at = start = index * every_ms
        for token in tokens:
            if token in (UM, "یعنی"):
                at += 200
                words.append([at, at + 250, token])
                at += 500
            else:
                words.append([at, at + 350, token])
                at += 400
        cues.append([start, at, " ".join(tokens)])
    return cues, words


SENTENCES = [["Do", "you", "know", "what", "patience", "means"], ["It", "means", UM, "to", "hold", "on"],
             ["But", "it", "is", "not", "silence"], ["It", "is", "trust", UM, "in", "Allah"],
             ["Think", "of", "a", "farmer"], ["He", "waits", "for", "many", "months"],
             ["And", "یعنی", "still", "he", "works"], ["That", "is", "the", "lesson"]]


def talk(lines=None, *, protected=(), seconds=None, width=1920, height=1080, islamic=False):
    """A talk on V1 from one file: ``lines`` spoken one every 5 s, ``protected`` recitation ranges (file time)."""
    lines = SENTENCES if lines is None else lines
    cues, words = spoken(lines)
    duration = seconds * 1000 if seconds else len(lines) * 5000
    editor = Editor(Project.new("Talk"))
    editor.set_sequence_settings(width=width, height=height, fps=30)
    source = Source(uuid.uuid4().hex, "talk.mp4", "talk.mp4", "Video", duration, True, True, width, height, 30.0,
                    transcript=cues, transcript_words=words, protected_ranges=[list(item) for item in protected])
    editor.add_clip(editor.add_source(source), "v1", start_ms=0, in_ms=0, duration_ms=duration)
    if islamic:
        editor.set_islamic_video("on")
    return editor


def shots(count=2, length=10000, width=1920, height=1080):
    """``count`` picture clips from different files touching on V1, each with 5 s of the file before and after it."""
    editor = Editor(Project.new("Family"))
    editor.set_sequence_settings(width=width, height=height, fps=30)
    for index in range(count):
        source = Source(uuid.uuid4().hex, f"shot{index}.mp4", f"shot{index}.mp4", "Video", length + 10000, True,
                        False, width, height, 30.0)
        editor.add_clip(editor.add_source(source), "v1", start_ms=index * length, in_ms=5000, duration_ms=length)
    return editor


def sound(editor, name, kind="", duration=120000):
    source = Source(uuid.uuid4().hex, name, name, "Audio", duration, False, True, sound_type=kind)
    return editor.add_source(source)


class Library:
    """The nasheed library as craft_steps reads it: find(path) -> the track record."""

    def __init__(self, tracks):
        self.tracks = {normalized_path(path): record for path, record in tracks.items()}

    def find(self, path):
        return self.tracks.get(normalized_path(path))


def gains(red=1.0, green=1.0, blue=1.0):
    return {"gain_r": red, "gain_g": green, "gain_b": blue, "lift_r": 0.0, "lift_g": 0.0, "lift_b": 0.0,
            "gamma_r": 1.0, "gamma_g": 1.0, "gamma_b": 1.0}


def brief_of(project, words=""):
    return edit_brief.build_brief(project, parse_instruction(words))


def playbook_for(style, brief):
    book = edit_compile.load_playbook(style)
    return edit_compile.steer(book, edit_compile.families_for(book, brief.instruction))


def stand_ins(measure=None, library=None):
    """The frame measure, the phrase-end measure and the nasheed library as compile_plan's own crafts call sees
    them (no render, no decode, no data folder)."""
    measure = measure or (lambda _project, _clip: gains(1.1, 1.0, 0.92))
    return (mock.patch.object(craft_steps, "_default_measure", measure),
            mock.patch.object(craft_steps, "_default_phrases", lambda _path: []),
            mock.patch.object(Editor, "nasheed_library", library))


def compiled(editor, style, words="", *, islamic=False, measure=None, library=None):
    project = editor.project
    brief = brief_of(project, words)
    playbook = playbook_for(style, brief)
    choices = edit_compile.default_choices(brief, playbook)
    first, second, third = stand_ins(measure, library)
    with first, second, third:
        made = edit_compile.compile_plan(project, brief, playbook, choices, languages=["en"], islamic=islamic,
                                         instruction=brief.instruction)
    return project, brief, playbook, made


def all_crafts(editor, style, words="", *, islamic=False, library=None, measure=None):
    """compile_plan (with the crafts wired in) and the crafts on their own, called as compile_plan calls them."""
    project, brief, playbook, made = compiled(editor, style, words, islamic=islamic, measure=measure,
                                              library=library)
    cold = (made.cold_open[2] - made.cold_open[1]) if made.cold_open else 0
    first, second, third = stand_ins(measure, library)
    with first, second, third:
        crafted = craft_steps.crafts(project, brief, playbook, made.slots, made.removed, islamic=islamic,
                                     cold_ms=cold, final_ms=made.duration_ms,
                                     steps=[step for step in made.steps if step.cmd.startswith("layout.")],
                                     graphics=[step for step in made.steps if edit_compile._span(step)])
    return project, brief, playbook, made, crafted


def wired(test, made, crafted):
    """Every craft step is in the compiled plan: compile_plan calls craft_steps itself."""
    plan = [(step.cmd, step.args) for step in made.steps]
    for step in crafted.first + crafted.last:
        test.assertIn((step.cmd, step.args), plan)


def checked(test, project, steps, scratch=None):
    """Every step validates and runs (a dry run on a copy); returns the scratch editor after them."""
    for step in steps:
        spec = command_layer.get(step.cmd)
        command_layer.validate(spec, step.args)
    editor = scratch or Editor(clone_data(project))
    auto_plan.dry_run(project, steps, {}, scratch=editor)
    test.assertEqual([(step.cmd, step.error) for step in steps if step.error], [])
    return editor


def cmds(steps):
    return [step.cmd for step in steps]


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        command_catalog.install_commands()


class SettingsTests(Base):
    def test_each_style_names_its_crafts(self):
        found = {key: craft_steps.settings(book) for key, book in edit_compile.playbooks().items()
                 if key in edit_brief.STYLE_IDS}
        self.assertTrue(found["calm_bayan"]["fillers"] and found["calm_bayan"]["audio_clean"] == "talk")
        self.assertEqual(found["calm_bayan"]["transitions"]["kinds"], [], "Calm: hard cuts")
        self.assertEqual(found["calm_bayan"]["music"]["nasheed"], "long", "Decision 51: a long talk's nasheed")
        self.assertEqual(found["warm_family"]["transitions"]["kinds"], ["cross_dissolve"])
        self.assertEqual(found["warm_family"]["audio_clean"], "none", "A family video keeps its natural sound")
        self.assertTrue(set(found["motion_graphics"]["transitions"]["kinds"]) <= {"zoom_blur", "whip_left",
                                                                                "whip_right"})
        for key, chosen in found.items():
            self.assertLessEqual(chosen["music"]["under_speech_db"], -12.0, key)
            self.assertEqual(chosen["music"]["music"], "asked", f"{key}: music only when the owner asks (68)")
            # No style turns sound accents on by itself beyond the one that always had them (the owner, 20 Nov 2026:
            # only when his own words ask, until the Islamic switch turns on by itself).
            self.assertEqual(chosen["sfx"]["per_min"] > 0, key == "motion_graphics", key)
            self.assertEqual(chosen["transitions"]["jump_cuts"], "asked", f"{key}: jump-cut mixes only when asked")
            self.assertLessEqual(chosen["sfx"]["gain_db"], -14.0, key)
            for name, value in chosen["colour"]["look"].items():
                low, high = craft_steps.LOOK_LIMITS[name]
                self.assertTrue(low <= value <= high, f"{key}: a light look only")

    def test_values_are_held_to_their_rules(self):
        chosen = craft_steps.settings({"moves": [], "crafts": {
            "colour": {"look": {"exposure": 2.0, "saturation": 0.2, "spin": 3}},
            "music": {"under_speech_db": -3, "nasheed": "always"}, "sfx": {"per_min": 50, "min_gap_ms": 500},
            "transitions": {"kinds": ["cross_dissolve", "made_up"], "per_min": 3}, "audio_clean": "loud"}})
        self.assertEqual(chosen["colour"]["look"], {"exposure": 0.3, "saturation": 0.85}, "No heavy grade")
        self.assertEqual(chosen["music"]["under_speech_db"], -12.0, "Never louder than -12 dB under speech")
        self.assertEqual(chosen["music"]["nasheed"], "asked")
        self.assertEqual((chosen["sfx"]["per_min"], chosen["sfx"]["min_gap_ms"]), (10.0, 6000))
        self.assertEqual(chosen["transitions"]["kinds"], ["cross_dissolve"])
        self.assertEqual(chosen["audio_clean"], "none")
        heavy = craft_steps.settings({"crafts": {"colour": {"heavy": True, "look": {"exposure": 2.0}}}})
        self.assertEqual(heavy["colour"]["look"], {"exposure": 2.0}, "Only when the playbook asks")

    def test_a_style_without_crafts_adds_nothing_by_itself(self):
        plain = craft_steps.settings({"moves": ["keep", "nasheed_bed"]})
        self.assertFalse(plain["fillers"] or plain["colour"]["balance"] or plain["colour"]["look"])
        self.assertEqual((plain["audio_clean"], plain["transitions"]["kinds"], plain["sfx"]["per_min"]),
                         ("none", [], 0))
        self.assertEqual(craft_steps.settings({"moves": ["sfx_accent"]})["sfx"]["per_min"], 6,
                         "A taught style's soft sound accents")


class FillerTests(Base):
    def test_fillers_go_with_clean_cut_edges(self):
        editor = talk()
        project = editor.project
        brief = brief_of(project)
        playbook = playbook_for("calm_bayan", brief)
        step, ranges = craft_steps.filler_step(project, brief, playbook, handle=150)
        self.assertIsNotNone(step)
        ums = [(start, end) for start, end, text in project.sources[0].transcript_words if text == UM]
        self.assertEqual(len(ranges), len(ums))
        for (low, high), (start, end) in zip(ums, ranges):
            self.assertLessEqual(start, low + 30)
            self.assertGreaterEqual(end, high - 30)
        kept = [(start, end) for start, end, text in project.sources[0].transcript_words if text != UM]
        self.assertTrue(all(edit_compile._clean_range(item, brief.duration_ms, kept, 150) for item in ranges),
                        "The cut rule: no cut inside a word, the handle beside the kept words")
        meaning = [(start, end) for start, end, text in project.sources[0].transcript_words if text == "یعنی"]
        self.assertFalse(any(start < meaning[0][1] and meaning[0][0] < end for start, end in ranges),
                         "A word that also means 'that is' stays")
        after = checked(self, project, [step])
        self.assertLess(after.project.duration_ms, project.duration_ms)

    def test_the_cuts_before_shift_the_filler_step(self):
        editor = talk()
        brief = brief_of(editor.project)
        playbook = playbook_for("calm_bayan", brief)
        _step, ranges = craft_steps.filler_step(editor.project, brief, playbook)
        removed = [(0, 2000)]
        step, again = craft_steps.filler_step(editor.project, brief, playbook, removed)
        self.assertEqual(again, ranges)
        self.assertEqual(step.args["ranges"], [[start - 2000, end - 2000] for start, end in ranges])

    def test_no_filler_cut_near_recitation_or_in_the_hook(self):
        editor = talk(protected=[(5000, 5900)])  # The first "um" (6.0 s) comes right after a recitation.
        brief = brief_of(editor.project)
        playbook = playbook_for("calm_bayan", brief)
        _step, ranges = craft_steps.filler_step(editor.project, brief, playbook)
        self.assertTrue(ranges and all(start >= 5900 + craft_steps.CUT_MARGIN_MS for start, _end in ranges))
        hook = edit_brief.Moment("m9", 15000, 20000)
        _step, held = craft_steps.filler_step(editor.project, brief, playbook, hook=hook)
        self.assertFalse(any(start < 20000 and 15000 < end for start, end in held))

    def test_styles_without_fillers_and_a_misread_transcript_cut_nothing(self):
        editor = talk()
        brief = brief_of(editor.project)
        for style in ("warm_family", "quiet_reflection"):
            self.assertEqual(craft_steps.filler_step(editor.project, brief, playbook_for(style, brief)), (None, []))
        noisy = talk([[UM, "a", UM, "b", UM, "c", UM]] * 8)
        brief = brief_of(noisy.project)
        self.assertEqual(craft_steps.filler_ranges(noisy.project, brief, playbook_for("calm_bayan", brief)), [],
                         "So many fillers is a misread transcript")


class CleaningTests(Base):
    def test_speech_gets_the_talk_chain_and_recitation_the_gentle_profile(self):
        import audio_cleanup
        editor = talk(protected=[(32000, 36000)])
        clip = editor.project.clips[0]
        editor.split_clip(clip.id, 30000)
        project = editor.project
        brief = brief_of(project)
        notes = []
        steps = craft_steps.cleaning_steps(project, brief, playbook_for("calm_bayan", brief), notes)
        self.assertEqual(cmds(steps), ["audio.processing", "audio.processing"])
        self.assertEqual(steps[0].args["values"], audio_cleanup.profile_values("Talk"))
        self.assertEqual(steps[1].args["values"], audio_cleanup.profile_values("Recitation"),
                         "Recitation is never processed harshly")
        checked(self, project, steps)
        self.assertTrue(notes)

    def test_the_owner_s_cleanup_and_calm_family_sound_stay(self):
        editor = talk()
        editor.set_clip_audio_processing(editor.project.clips[0].id, {"highpass_hz": 100})
        brief = brief_of(editor.project)
        self.assertEqual(craft_steps.cleaning_steps(editor.project, brief, playbook_for("calm_bayan", brief), []), [])
        other = talk()
        brief = brief_of(other.project)
        self.assertEqual(craft_steps.cleaning_steps(other.project, brief, playbook_for("warm_family", brief), []), [])
        asked = brief_of(other.project, "clean the audio")
        self.assertEqual(cmds(craft_steps.cleaning_steps(other.project, asked, playbook_for("warm_family", asked),
                                                         [])), ["audio.processing"], "The owner's words ask")

    def test_the_owner_s_complete_edit_words_ask_for_voice_and_colour(self):
        """The owner's IMG_7188 words (17 Nov 2026): "coloring", "voice" and "complete edit" were not read."""
        words = "is ku compleme edit karna ha, coloring, voice, aur animation etc"
        reading = parse_instruction(words)
        for intent in ("complete_edit", "color_grade", "audio_cleanup", "motion_graphics"):
            self.assertIn(intent, reading.intents)
        self.assertEqual(parse_instruction("add a voice over").intents, ["voice_over"], "a voice-over is not cleanup")
        other = talk()
        for asked in (words, "full edit please"):
            brief = brief_of(other.project, asked)
            self.assertEqual(cmds(craft_steps.cleaning_steps(other.project, brief, playbook_for("warm_family", brief),
                                                             [])), ["audio.processing"], asked)
            self.assertTrue(craft_steps._asked(brief.instruction, "color_grade"), asked)


class ColourTests(Base):
    def test_a_gentle_white_balance_once_per_file_and_the_style_s_light_look(self):
        editor = talk()
        editor.split_clip(editor.project.clips[0].id, 20000)
        project = editor.project
        brief = brief_of(project)
        calls = []

        def measure(_project, clip_id):
            calls.append(clip_id)
            return gains(1.1, 1.0, 0.92)
        steps = craft_steps.colour_steps(project, brief, playbook_for("calm_bayan", brief), [], measure=measure)
        self.assertEqual(len(calls), 1, "One frame measured for one file")
        self.assertEqual(cmds(steps), ["effect.color_match", "effect.color_match"])
        self.assertEqual((steps[0].args["params"]["gain_r"], steps[0].args["params"]["gain_b"]), (1.05, 0.96),
                         "Half the cast taken out")
        family = craft_steps.colour_steps(project, brief, playbook_for("warm_family", brief), [], measure=measure)
        looks = [step for step in family if step.cmd == "effect.apply_preset"]
        self.assertEqual(looks[0].args["params"], {"temperature": 0.05, "saturation": 1.05})
        checked(self, project, family)

    def test_no_correction_for_a_strong_or_tiny_cast_a_graded_clip_or_simple_words(self):
        editor = talk()
        project = editor.project
        brief = brief_of(project)
        book = playbook_for("calm_bayan", brief)
        for cast in (gains(1.5, 1.0, 0.7), gains(1.01, 1.0, 0.99)):
            self.assertEqual(craft_steps.colour_steps(project, brief, book, [], measure=lambda *_: cast), [])
        editor.add_effect(project.clips[0].id, "color")
        self.assertEqual(craft_steps.colour_steps(editor.project, brief, book, [],
                                                  measure=lambda *_: gains(1.1)), [], "The owner's grade stays")
        simple = brief_of(talk().project, "simple")
        self.assertEqual(craft_steps.colour_steps(talk().project, simple, playbook_for("warm_family", simple), [],
                                                  measure=lambda *_: gains(1.1)), [])


class TransitionTests(Base):
    def test_a_soft_dissolve_at_a_real_shot_change(self):
        editor = shots()
        project, _brief, _book, made, crafted = all_crafts(editor, "warm_family")
        added = [step for step in crafted.last if step.cmd == "transition.add"]
        self.assertEqual(len(added), 1)
        self.assertEqual((added[0].args["kind"], added[0].args["duration_ms"]), ("cross_dissolve", 500))
        self.assertEqual((added[0].args["outgoing_id"], added[0].args["incoming_id"]),
                         (project.clips[0].id, project.clips[1].id))
        wired(self, made, crafted)
        checked(self, project, made.steps)

    def test_calm_styles_keep_hard_cuts_and_the_owner_can_say_no(self):
        editor = shots()
        _project, _brief, _book, _made, crafted = all_crafts(editor, "calm_bayan")
        self.assertNotIn("transition.add", cmds(crafted.last))
        for words in ("no transitions", "simple"):
            _project, _brief, _book, _made, crafted = all_crafts(shots(), "warm_family", words)
            self.assertNotIn("transition.add", cmds(crafted.last), words)

    def test_never_on_recitation_never_where_a_cut_renames_the_clip(self):
        editor = shots()
        project = editor.project
        brief = brief_of(project)
        book = playbook_for("warm_family", brief)
        brief.protected = [(9000, 12000, "recitation")]
        self.assertEqual(craft_steps.transition_steps(project, brief, book, [], 0, 20000, []), [])
        brief.protected = []
        self.assertEqual(craft_steps.transition_steps(project, brief, book, [(2000, 4000)], 0, 18000, []), [],
                         "A cut inside the outgoing clip gives the piece at the shot change a new id")
        for removed in ([(12000, 14000)], [(8000, 11000)]):  # Inside the incoming clip; across the shot change.
            steps = craft_steps.transition_steps(project, brief, book, removed, 0, 17000, [])
            self.assertEqual(len(steps), 1, removed)
            cut = auto_plan.Step("timeline.extract_many", {"ranges": [list(item) for item in removed]})
            checked(self, project, [cut] + steps)

    def test_density_and_motion_kinds(self):
        editor = shots(count=30, length=4000)
        project = editor.project
        brief = brief_of(project)
        book = playbook_for("motion_graphics", brief)
        steps = craft_steps.transition_steps(project, brief, book, [], 0, 120000, [])
        self.assertEqual(len(steps), int(3 * 120000 / 60000), "3 a minute")
        times = [project.clip(step.args["incoming_id"]).start_ms for step in steps]
        self.assertTrue(all(b - a >= 8000 for a, b in zip(times, times[1:])))
        self.assertTrue({step.args["kind"] for step in steps} <= {"zoom_blur", "whip_left", "whip_right"})
        checked(self, project, steps)


class SoundAccentTests(Base):
    def test_soft_shipped_sounds_with_the_graphics_on_an_empty_track(self):
        editor = shots(count=3)
        project, _brief, _book, made, crafted = all_crafts(editor, "motion_graphics")
        added = [step for step in crafted.last if step.cmd == "clip.add"]
        self.assertTrue(added)
        self.assertEqual({step.args["track_id"] for step in added}, {"a1"})
        starts = [step.args["start_ms"] for step in added]
        self.assertTrue(all(b - a >= 7000 for a, b in zip(starts, starts[1:])), "At most one per 7 s")
        self.assertLessEqual(len(added), max(1, int(8 * made.duration_ms / 60000)))
        records = [step.args["source"] for step in crafted.last if step.cmd == "media.add"]
        self.assertTrue(records and all(Path(item["path"]).is_file() and item["sound_type"] == "effects"
                                        and item["duration_ms"] <= craft_steps.SFX_LONGEST_MS for item in records))
        self.assertTrue(all("motion_assets" in item["path"] for item in records), "Only sounds Cutroom ships")
        self.assertEqual(crafted.last[-1].cmd, "track.state")
        self.assertLessEqual(crafted.last[-1].args["gain_db"], -12)
        wired(self, made, crafted)
        checked(self, project, made.steps)

    def test_none_on_an_islamic_video_or_a_calm_style(self):
        _project, _brief, _book, _made, crafted = all_crafts(shots(count=3), "motion_graphics", islamic=True)
        self.assertFalse({"clip.add", "media.add"} & set(cmds(crafted.last)))
        self.assertIn("No sound accents: this is an Islamic video (question 175).", crafted.notes)
        _project, _brief, _book, _made, crafted = all_crafts(shots(count=3), "warm_family")
        self.assertNotIn("clip.add", cmds(crafted.last))

    def test_never_near_recitation_and_the_owner_s_own_sounds_first(self):
        editor = talk(seconds=60)
        mine = sound(editor, "my-whoosh.wav", "effects", duration=600)
        project = editor.project
        brief = brief_of(project)
        book = playbook_for("motion_graphics", brief)
        brief.protected = [(20000, 30000, "recitation")]
        slots = [Slot("title", at, at + 2000) for at in (1000, 10000, 19000, 25000, 31000, 40000, 50000)]
        steps = craft_steps.sfx_steps(project, brief, book, slots, [], 0, 60000, [], islamic=False,
                                      probe=mock.Mock(side_effect=AssertionError("no probe for own sounds")))
        placed = [step.args["start_ms"] for step in steps if step.cmd == "clip.add"]
        self.assertTrue(placed)
        self.assertFalse(any(20000 - craft_steps.PROTECTED_MARGIN_MS - craft_steps.SFX_PLAY_MS < at
                             < 30000 + craft_steps.PROTECTED_MARGIN_MS for at in placed))
        self.assertEqual({step.args["source_id"] for step in steps if step.cmd == "clip.add"}, {mine})
        self.assertNotIn("media.add", cmds(steps))
        checked(self, project, steps)

    def test_no_empty_sound_track_no_accent(self):
        editor = shots(count=3)
        for track in ("a1", "a2"):
            editor.add_clip(sound(editor, f"{track}.wav"), track, start_ms=0, in_ms=0, duration_ms=1000)
        project, brief, book, made = compiled(editor, "motion_graphics")
        notes = []
        steps = craft_steps.sfx_steps(project, brief, book, made.slots, made.removed, 0, made.duration_ms, notes,
                                      islamic=False)
        self.assertEqual(steps, [])
        self.assertIn("No sound accents: there is no empty sound track for them.", notes)


class BedTests(Base):
    def library(self, editor, voice="voice only", name="nasheed.mp3", duration=120000):
        source_id = sound(editor, name, "music", duration=duration)
        return source_id, Library({name: {"path": name, "voice": voice, "origin": "owner"}})

    def bed(self, project, brief, playbook, notes=None, *, islamic, library=None, final_ms=None, ends=()):
        book = playbook_for(playbook, brief) if isinstance(playbook, str) else playbook
        return craft_steps.bed_steps(project, brief, book, [], 0, final_ms or brief.duration_ms,
                                     [] if notes is None else notes, islamic=islamic,
                                     library=Library({}) if library is None else library,
                                     phrases=lambda _path: list(ends))

    def test_a_long_bayan_gets_the_owner_s_nasheed_paused_under_recitation(self):
        editor = talk(protected=[(300000, 320000)], seconds=620, islamic=True)
        nasheed, library = self.library(editor)
        sound(editor, "song.mp3", "music")  # Ordinary music: never in an Islamic video.
        project = editor.project
        brief = brief_of(project)
        steps = self.bed(project, brief, "calm_bayan", islamic=True, library=library)
        self.assertEqual(cmds(steps), ["audio.background_nasheed"])
        self.assertEqual(steps[0].args, {"source_id": nasheed, "under_speech_db": -20.0})
        after = checked(self, project, steps).project
        bed = [clip for clip in after.clips if clip.source_id == nasheed]
        self.assertTrue(bed)
        self.assertFalse(any(clip.start_ms < 320000 and 300000 < clip.end_ms for clip in bed),
                         "Nothing plays over the recitation")

    def test_an_islamic_video_never_gets_ordinary_music(self):
        editor = talk(seconds=620, islamic=True)
        song = sound(editor, "song.mp3", "music")
        brief = brief_of(editor.project, "add music")
        notes = []
        steps = self.bed(editor.project, brief, "calm_bayan", notes, islamic=True)
        self.assertTrue(any("No ordinary music" in note for note in notes))
        self.assertNotIn(song, str(steps))
        import bed_library  # The bed it gets instead: Cutroom's own voice-only nasheed (18 Nov 2026), never music.
        records = [step.args["source"] for step in steps if step.cmd == "media.add"]
        self.assertTrue(records and all(bed_library.is_shipped_nasheed(item["path"]) for item in records))
        _id, library = self.library(editor, voice="instruments", name="band.mp3")
        self.assertEqual(craft_steps.nasheed_sources(editor.project, library), [], "Never 'instruments'")

    def test_a_short_bayan_and_shorts_wait_until_the_owner_asks(self):
        editor = talk(islamic=True)
        nasheed, library = self.library(editor)
        brief = brief_of(editor.project)
        ends = list(range(5000, 120000, 5000))
        for style in ("calm_bayan", "reminder_short", "talking_head_motion_short"):
            self.assertEqual(self.bed(editor.project, brief, style, islamic=True, library=library, ends=ends), [],
                             style)
        asked = brief_of(editor.project, "with a nasheed")
        steps = self.bed(editor.project, asked, "reminder_short", islamic=True, library=library, ends=ends)
        self.assertEqual(steps[0].args, {"source_id": nasheed, "under_speech_db": -18.0, "phrase_ends_ms": ends})
        checked(self, editor.project, steps)

    def test_a_nasheed_longer_than_the_video_needs_its_phrase_ends(self):
        editor = talk(islamic=True)
        _nasheed, library = self.library(editor)
        asked = brief_of(editor.project, "with a nasheed")
        notes = []
        self.assertEqual(self.bed(editor.project, asked, "reminder_short", notes, islamic=True, library=library), [])
        self.assertTrue(any("phrase" in note for note in notes), "Never cut inside a phrase")

    def test_other_videos_get_music_only_when_he_asks_never_louder_than_minus_12(self):
        editor = shots(count=3)
        song = sound(editor, "song.mp3", "music", duration=20000)
        brief = brief_of(editor.project)
        self.assertEqual(self.bed(editor.project, brief, "warm_family", islamic=False, final_ms=30000), [],
                         "Decision 68: only when he asks")
        asked = brief_of(editor.project, "add music")
        loud = dict(playbook_for("warm_family", asked), crafts={"music": {"under_speech_db": -2}})
        steps = self.bed(editor.project, asked, loud, islamic=False, final_ms=30000)
        self.assertEqual(steps[0].args, {"source_id": song, "under_speech_db": -12.0})
        checked(self, editor.project, steps)
        said_no = brief_of(editor.project, "no music")
        self.assertEqual(self.bed(editor.project, said_no, "warm_family", islamic=False, final_ms=30000), [])

    def test_a_bed_already_there_stays(self):
        editor = talk(seconds=620, islamic=True)
        nasheed, library = self.library(editor)
        editor.add_clip(nasheed, "a2", start_ms=0, in_ms=0, duration_ms=60000)
        brief = brief_of(editor.project)
        notes = []
        self.assertEqual(self.bed(editor.project, brief, "calm_bayan", notes, islamic=True, library=library), [])
        self.assertIn("The music or nasheed already on the timeline stays as it is.", notes)


OVERNIGHT = ("a pro edit, sound effects, background music / nasheeds, fade or mix transitions on the cuts")


def bed_clips(project):
    track = next((item for item in project.tracks if item.name == craft_steps.BACKGROUND_TRACK), None)
    return [clip for clip in project.clips if track is not None and clip.track_id == track.id]


class OwnBedTests(Base):
    """18 Nov 2026: the owner asked every overnight edit for "background music / nasheeds"; the Media Bin had none, so
    every edit had no bed. Now Cutroom's own CC0 bed is brought in (music on another video, a voice-only nasheed on
    an Islamic one), laid with the bed command (under the voice, paused over recitation); his own bed wins."""

    def test_no_bed_in_the_bin_gets_cutroom_s_own_music_on_another_video(self):
        import bed_library
        editor = talk(seconds=60, width=1080, height=1920)
        project, brief, _book, made, crafted = all_crafts(editor, "talking_head_motion_short", OVERNIGHT)
        added = [step for step in crafted.last if step.cmd == "media.add"
                 and "music" in Path(step.args["source"]["path"]).parts]
        self.assertEqual(len(added), 1, cmds(crafted.last))
        record = added[0].args["source"]
        bed = bed_library.shipped(record["path"])
        self.assertEqual((bed["kind"], record["sound_type"]), ("music", "music"))
        lay = [step for step in crafted.last if step.cmd == "audio.background_nasheed"]
        self.assertEqual(len(lay), 1)
        self.assertEqual(lay[0].args["source_id"], record["id"])
        self.assertEqual(lay[0].args["phrase_ends_ms"], bed["phrase_ends_ms"], "Cut only at its measured cut points")
        self.assertLessEqual(lay[0].args["under_speech_db"], -18.0)
        self.assertLess(crafted.last.index(added[0]), crafted.last.index(lay[0]))
        self.assertTrue(any("Cutroom's own" in note and bed["title"] in note for note in crafted.notes),
                        "The note says which bed and why")
        wired(self, made, crafted)
        after = checked(self, project, made.steps).project
        clips = bed_clips(after)
        self.assertTrue(clips)
        self.assertGreaterEqual(max(clip.end_ms for clip in clips), after.duration_ms - 6000, "Under the whole video")
        self.assertTrue(any(key[1] <= -18.0 for clip in clips for key in clip.volume_keys), "Low under the voice")

    def test_an_islamic_talk_gets_a_voice_only_nasheed_and_no_accents(self):
        import bed_library
        import nasheeds
        editor = talk(protected=[(20000, 26000)], seconds=60, width=1080, height=1920, islamic=True)
        sound(editor, "song.mp3", "music")  # Ordinary music of his: never on an Islamic video.
        project, brief, _book, made, crafted = all_crafts(editor, "talking_head_motion_short", OVERNIGHT,
                                                          islamic=True)
        records = [step.args["source"] for step in crafted.last if step.cmd == "media.add"]
        self.assertEqual(len(records), 1, "Only the bed: no sound accents on an Islamic video")
        bed = bed_library.shipped(records[0]["path"])
        self.assertEqual((bed["kind"], bed["voice"]), ("nasheed", "voice only"))
        self.assertNotIn("clip.add", cmds(crafted.last))
        self.assertIn("No sound accents: this is an Islamic video (question 175).", crafted.notes)
        after = checked(self, project, made.steps).project
        self.assertEqual(nasheeds.ordinary_music(after), [source.id for source in after.sources
                                                          if source.name == "song.mp3"])
        spans = nasheeds.recitation_spans(after)
        self.assertTrue(spans)
        for clip in bed_clips(after):
            self.assertFalse(any(clip.start_ms < high and low < clip.end_ms for low, high in spans),
                             "The bed pauses over the recitation")
        for step in crafted.last:
            span = edit_compile._span(step)
            self.assertFalse(span and edit_compile._hits(*span, brief.protected), step)

    def test_his_own_bed_always_wins(self):
        editor = talk(seconds=60)
        song = sound(editor, "my-song.mp3", "music", duration=40000)  # Plays whole: no phrase ends are measured.
        _project, _brief, _book, _made, crafted = all_crafts(editor, "talking_head_motion_short",
                                                             "add background music", library=Library({}))
        self.assertNotIn("media.add", [step.cmd for step in crafted.last
                                       if "music" in str(step.args.get("source", {}).get("path", ""))])
        lay = [step for step in crafted.last if step.cmd == "audio.background_nasheed"]
        self.assertEqual(lay[0].args["source_id"], song)

    def test_no_bed_unless_asked_and_no_music_when_he_says_no(self):
        for words in ("", "no music"):
            _project, _brief, _book, _made, crafted = all_crafts(talk(seconds=60), "talking_head_motion_short",
                                                                 words)
            self.assertNotIn("audio.background_nasheed", cmds(crafted.last), words)

    def test_the_mood_comes_from_the_words(self):
        import bed_library
        picked = {}
        for words in ("add background music, serious", "add background music, happy"):
            _project, _brief, _book, _made, crafted = all_crafts(talk(seconds=60), "calm_bayan", words)
            record = next(step.args["source"] for step in crafted.last if step.cmd == "media.add")
            picked[words] = bed_library.shipped(record["path"])
        serious, happy = picked.values()
        self.assertIn("serious", serious["moods"])
        self.assertIn("lively", happy["moods"])


class TalkingHeadSoundTests(Base):
    """The overnight edits asked for "sound effects" and "fade or mix transitions on the cuts" and got neither: the
    words were not read, and the cuts inside a talk could never take a transition. Now, when his words ask: soft
    accents with the graphics and punch-ins (about -18 dB) and short mixes on the cuts inside the talk; nothing of
    it by itself (the owner, 20 Nov 2026), and no accent on an Islamic video."""

    def test_nothing_by_itself_until_his_words_ask(self):
        """The owner, 20 Nov 2026: no accents, jump-cut mixes or bed by default yet (the Islamic switch first)."""
        _project, _brief, _book, _made, crafted = all_crafts(talk(seconds=60, width=1080, height=1920),
                                                             "talking_head_motion_short")
        self.assertFalse({"clip.add", "media.add", "audio.background_nasheed", craft_steps.JUMP_COMMAND}
                         & set(cmds(crafted.last)), cmds(crafted.last))

    def test_accents_with_the_graphics_and_punch_ins(self):
        editor = talk(seconds=60, width=1080, height=1920)
        project, _brief, book, made, crafted = all_crafts(editor, "talking_head_motion_short", "add sound effects")
        placed = [step for step in crafted.last if step.cmd == "clip.add"]
        self.assertTrue(placed, crafted.notes)
        starts = [step.args["start_ms"] for step in placed]
        self.assertTrue(all(b - a >= 6000 for a, b in zip(starts, starts[1:])))
        self.assertLessEqual(len(placed), max(1, int(8 * made.duration_ms / 60000)))
        level = [step for step in crafted.last if step.cmd == "track.state"]
        self.assertEqual(level[0].args["gain_db"], -18.0, "Quiet under the voice")
        wired(self, made, crafted)
        checked(self, project, made.steps)
        marks = craft_steps.punch_marks(project, [step for step in made.steps if step.cmd == "effect.apply_preset"],
                                        made.removed, 0)
        self.assertTrue(marks, "The style punches in")
        brief = brief_of(project, "add sound effects")
        alone = craft_steps.sfx_steps(project, brief, playbook_for("talking_head_motion_short", brief), [], [], 0,
                                      made.duration_ms, [], islamic=False, punches=marks)
        reasons = [step.reason for step in alone if step.cmd == "clip.add"]
        self.assertTrue(reasons and all("punch-in" in reason for reason in reasons), "A whoosh with a punch-in")

    def test_no_accent_for_a_graphic_that_was_left_out(self):
        editor = talk(seconds=60)
        project = editor.project
        brief = brief_of(project, "sound effects please")
        book = playbook_for("talking_head_motion_short", brief)
        slots = [Slot("accent", at, at + 1500) for at in (2000, 12000, 22000, 32000)]
        placed = craft_steps.sfx_steps(project, brief, book, slots, [], 0, 60000, [], islamic=False,
                                       graphics=[auto_plan.Step("graphic.insert_motion_overlay",
                                                                {"start_ms": 12000, "duration_ms": 1500})])
        self.assertEqual([step.args["start_ms"] for step in placed if step.cmd == "clip.add"], [12000],
                         "Only the graphic that is on the timeline gets a sound")

    def test_no_accents_when_he_says_no_and_a_few_when_a_calm_style_is_asked(self):
        _project, _brief, _book, _made, crafted = all_crafts(talk(seconds=60), "talking_head_motion_short",
                                                             "no sound effects")
        self.assertNotIn("clip.add", cmds(crafted.last))
        self.assertTrue(craft_steps.sfx_asked(parse_instruction("add some sound effects")))
        self.assertFalse(craft_steps.sfx_asked(parse_instruction("sound effects nahi")))
        _project, _brief, _book, _made, calm = all_crafts(talk(seconds=60), "reminder_short")
        self.assertNotIn("clip.add", cmds(calm.last), "A calm style has none by itself")
        _project, _brief, _book, _made, asked = all_crafts(talk(seconds=60), "reminder_short", "add sound effects")
        self.assertIn("clip.add", cmds(asked.last), "A few when he asks")

    PAUSES = [(3800, 5000), (8800, 10000), (13800, 15000), (18800, 20000), (23800, 25000), (28800, 30000),
              (33800, 35000), (38800, 40000)]  # The pauses between the talk's lines, as the structure cuts them.

    def jump(self, editor, words, *, islamic=False):
        project = editor.project
        brief = brief_of(project, words)
        book = playbook_for("talking_head_motion_short", brief)
        final = brief.duration_ms - sum(end - start for start, end in self.PAUSES)
        notes = []
        steps = craft_steps.jump_steps(project, brief, book, self.PAUSES, 0, final, notes, islamic=islamic)
        return project, brief, steps, notes, final

    def test_transitions_on_the_cuts_inside_the_talk_when_asked(self):
        """His overnight words: "fade or mix transitions on the cuts" - every cut stayed a hard cut."""
        project, brief, steps, notes, final = self.jump(talk(seconds=60), OVERNIGHT)
        self.assertEqual(cmds(steps), [craft_steps.JUMP_COMMAND], notes)
        args = steps[0].args
        self.assertTrue(set(args["kinds"]) <= {"cross_dissolve", "dip_to_white"})
        # Proof run 7 (4 Dec 2026): a dip to white between two cuts of the same speaker flashed the frame white at
        # 14 s - a talking head gets soft mixes ("short fade or mix transitions", his standing order).
        self.assertNotIn("dip_to_white", args["kinds"])
        self.assertTrue(100 <= args["duration_ms"] <= 300)
        times = args["times_ms"]
        self.assertTrue(len(times) >= 2 and all(b - a >= 6000 for a, b in zip(times, times[1:])), times)
        self.assertLessEqual(len(times), max(1, int(5 * final / 60000)))
        self.assertTrue(set(times) <= set(craft_steps.jump_cut_times(self.PAUSES, 0, final, brief.duration_ms)))
        self.assertTrue(any("cuts inside the talk" in note for note in notes))
        cut = auto_plan.Step("timeline.extract_many", {"ranges": [list(item) for item in self.PAUSES]})
        after = checked(self, project, [cut] + steps).project
        tracks = {clip.track_id for clip in after.clips if after.source(clip.source_id).name == "talk.mp4"}
        self.assertGreater(len(tracks), 1, "A mix overlaps the two pieces of the talk")
        for words in ("", "no transitions"):
            self.assertEqual(self.jump(talk(seconds=60), words)[2], [], f"Hard cuts unless he asks ({words!r})")

    def test_an_islamic_video_gets_soft_mixes_never_near_recitation(self):
        editor = talk(protected=[(20100, 23700)], seconds=60, islamic=True)  # Between two of the pauses.
        project, brief, steps, _notes, _final = self.jump(editor, "fade transitions on the cuts", islamic=True)
        self.assertEqual(len(steps), 1)
        self.assertTrue(set(steps[0].args["kinds"]) <= set(craft_steps.CALM_JUMP_KINDS))
        protected = [(edit_compile.remap(a, self.PAUSES), edit_compile.remap(b, self.PAUSES))
                     for a, b, *_rest in brief.protected]
        for at in steps[0].args["times_ms"]:
            self.assertFalse(craft_steps._near(at - 300, at + 300, protected, craft_steps.PROTECTED_MARGIN_MS))
        cut = auto_plan.Step("timeline.extract_many", {"ranges": [list(item) for item in self.PAUSES]})
        checked(self, project, [cut] + steps)


class TransitionsAtCutsTests(Base):
    """The Editor method behind transition.at_cuts: a jump cut's clips are found by the cut's time."""

    def pieces(self, protected=()):
        editor = Editor(Project.new("Cuts"))
        editor.set_sequence_settings(width=1920, height=1080, fps=30)
        source = Source(uuid.uuid4().hex, "talk.mp4", "talk.mp4", "Video", 60000, True, True, 1920, 1080, 30.0,
                        protected_ranges=[list(item) for item in protected])
        talk_id = editor.add_source(source)
        editor.add_clip(talk_id, "v1", start_ms=0, in_ms=0, duration_ms=10000)
        editor.add_clip(talk_id, "v1", start_ms=10000, in_ms=12000, duration_ms=10000)
        editor.add_clip(talk_id, "v1", start_ms=20000, in_ms=24000, duration_ms=10000)
        return editor

    def test_a_short_mix_at_each_cut_by_its_time(self):
        editor = self.pieces()
        self.assertEqual(editor.transitions_at_cuts([10000, 20000, 5000], ["cross_dissolve"], 200), 1,
                         "The second cut's outgoing piece moved up with the first mix; 5 s is no cut")
        moved = [clip for clip in editor.project.clips if clip.track_id != "v1"]
        self.assertEqual(len(moved), 1)
        self.assertEqual(moved[0].start_ms, 9900)
        editor.undo()
        self.assertEqual(editor.transitions_at_cuts([20000], ["dip_to_white"], 200), 1)

    def test_never_near_recitation_and_refused_when_nothing_fits(self):
        editor = self.pieces(protected=[(12000, 13000)])  # Right after the first cut (file time 12 s).
        with self.assertRaises(ValueError):
            editor.transitions_at_cuts([10000], ["cross_dissolve"], 200)
        with self.assertRaises(ValueError):
            editor.transitions_at_cuts([3000], ["cross_dissolve"], 200)
        for bad in ([], ["10000"], [True]):
            with self.assertRaises(ValueError):
                editor.transitions_at_cuts(bad)
        with self.assertRaises(ValueError):
            editor.transitions_at_cuts([20000], ["made_up"])

    def test_the_command_is_in_the_catalog(self):
        spec = command_layer.get(craft_steps.JUMP_COMMAND)
        self.assertEqual(spec.method, "transitions_at_cuts")


class WholeEditTests(Base):
    def test_every_craft_step_is_a_valid_command_and_the_plan_runs(self):
        for style, editor, islamic in (("motion_graphics", shots(count=3), False), ("warm_family", shots(), False),
                                       ("calm_bayan", talk(protected=[(20000, 24000)]), True)):
            with self.subTest(style=style):
                project, _brief, _book, made, crafted = all_crafts(editor, style, islamic=islamic)
                self.assertTrue(crafted.first + crafted.last, style)
                wired(self, made, crafted)
                checked(self, project, made.steps)

    def test_the_same_project_gives_the_same_steps(self):
        def run():
            _project, _brief, _book, _made, crafted = all_crafts(editor, "motion_graphics")
            return [(step.cmd, step.args) for step in crafted.first + crafted.last], crafted.notes
        editor = shots(count=3)
        self.assertEqual(run(), run())

    def test_an_islamic_edit_has_no_music_and_nothing_over_recitation(self):
        editor = talk(protected=[(20000, 24000)], islamic=True)
        sound(editor, "song.mp3", "music")
        project, brief, _book, made, crafted = all_crafts(editor, "calm_bayan", islamic=True)
        self.assertFalse({"clip.add", "media.add", "audio.background_nasheed"} & set(cmds(crafted.last)))
        for step in crafted.last:
            span = edit_compile._span(step)
            self.assertFalse(span and edit_compile._hits(*span, brief.protected), step)


if __name__ == "__main__":
    unittest.main()
