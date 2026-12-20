"""Nothing lands on or inside a protected part (helper BAYAN; the owner's request 109, register items 28 and 32).

A protected part of a recording (Quran recitation, Arabic quotations: Media > Protected ranges) is never cut, split,
sped up, replaced or covered. VALIDATE-M once saw a star icon placed over a protected recitation; BRAIN fixed that in
the compiler. This module tries EVERY command that places or moves something against one protected part, as a table:

  editor   the command run by hand (the Editor): "refused" (an error, the project unchanged), "kept out" (it runs and
           nothing lands on the part) or "owner" (the owner may do it by hand - his own changeable rules No music
           under recitation and No zoom on recitation, and a plain text, a move or a Lift / Extract by In / Out
           he chooses; QUESTIONS/OPEN.md question 193);
  ai       the same command as a step of an AI plan, through the check every plan of the edit brain goes through
           (agent_runtime.validate_steps with the starter rules): "refused" or "kept out" - never "owner".

Then the brain's compiled plans themselves (every playbook, a Bayan, a Short from a talk with a recitation inside):
compiled, checked and applied, with nothing on the recitation. The judge here (problems) is written in this test,
not borrowed from the code it checks. No network, no files: the media are records only.
"""

from __future__ import annotations

import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock
import uuid

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

import agent_runtime
import auto_plan
import command_catalog
import command_fixtures
import command_layer
from command_args import coerce
import edit_brief
import edit_compile
import motion_templates
from project import Editor, Project, Source, new_id
from rules_engine import RuleStore

LOW, HIGH = 3000, 6000        # The protected part of talk.mp4, in the media and (clip v1a) on the timeline.
FRAME = 40
KEPT_TRACKS = ("quran verses", "quran translation")


# ----------------------------------------------------------------------------- the judge
def _value_at(keys, at: float) -> float:
    keys = sorted(keys, key=lambda key: key.time_ms)
    if at <= keys[0].time_ms:
        return float(keys[0].value)
    for first, second in zip(keys, keys[1:]):
        if first.time_ms <= at <= second.time_ms:
            if getattr(first, "interpolation", "") == "hold":
                return float(first.value)
            share = (at - first.time_ms) / max(1, second.time_ms - first.time_ms)
            return float(first.value) + (float(second.value) - float(first.value)) * share
    return float(keys[-1].value)


def _scales(project, source_id: str, low: int, high: int) -> dict:
    """{media ms (every 20 ms of the protected part): the transform scale it is shown with (all of them)}."""
    found: dict = {}
    for clip in project.clips:
        if clip.source_id != source_id or clip.is_group or not clip.enabled:
            continue
        speed = float(clip.speed or 1.0)
        offset = getattr(clip, "effect_offset_ms", 0) or 0
        for media in range(low, high, 20):
            if not clip.in_ms <= media < clip.in_ms + clip.duration_ms * speed:
                continue
            local = (media - clip.in_ms) / speed + offset
            value = 1.0
            for effect in clip.effects:
                if effect.enabled and effect.kind in ("transform", "zoom", "punch_in", "ken_burns"):
                    keys = effect.keyframes.get("scale") or []
                    value *= _value_at(keys, local) if keys else float(effect.params.get("scale", 1.0) or 1.0)
            found[media] = max(found.get(media, 0.0), value)
    return found


def _zoomed(before, after, source_id: str, low: int, high: int) -> bool:
    """A zoom on the protected part that was not there before (a Short's frame-filling scale stays as it was)."""
    earlier, now = _scales(before, source_id, low, high), _scales(after, source_id, low, high)
    return any(value > 1.001 and abs(value - earlier.get(media, 1.0)) > 0.001 for media, value in now.items())


def _audible(project, clip, start: float, end: float) -> bool:
    track = project.track(clip.track_id)
    if track.muted or not getattr(clip, "sound", True):
        return False
    base = float(clip.audio_gain_db) + float(track.gain_db or 0.0)
    keys = sorted(clip.volume_keys, key=lambda key: key[0]) if clip.volume_keys else []
    if not keys:
        return base > -50
    at = start
    while at <= end:
        local = at - clip.start_ms
        earlier = [key for key in keys if key[0] <= local]
        later = [key for key in keys if key[0] > local]
        if earlier and later:
            (t0, v0), (t1, v1) = earlier[-1][:2], later[0][:2]
            value = v0 + (v1 - v0) * (local - t0) / max(1, t1 - t0)
        else:
            value = (earlier[-1] if earlier else later[0])[1]
        if base + float(value) > -50:
            return True
        at += 20
    return False


def problems(before, after, source_id: str, low: int = LOW, high: int = HIGH, *, derived: bool = False) -> list:
    """What happened to the protected part [low, high) of ``source_id`` between ``before`` and ``after``, in short
    words: "cut", "split", "speed", "piece", "zoom", "graphic", "sound", "emphasis". [] when nothing."""
    found = []
    shows = []
    for clip in after.clips:
        if clip.source_id != source_id or clip.is_group or not clip.enabled:
            continue
        speed = float(clip.speed or 1.0)
        first, last = max(low, clip.in_ms), min(high, clip.in_ms + clip.duration_ms * speed)
        if last <= first:
            continue
        if abs(speed - 1.0) > 1e-6:
            found.append("speed")
        on_timeline = (clip.start_ms + (first - clip.in_ms) / speed, clip.start_ms + (last - clip.in_ms) / speed)
        shows.append((clip, first, last, on_timeline))
    kinds: dict = {}
    for clip, first, last, on_timeline in shows:
        kinds.setdefault(after.track(clip.track_id).kind, []).append((first, last, on_timeline))
    whole = high - low
    for items in kinds.values():
        total = sum(last - first for first, last, _span in items)
        if total > whole + FRAME:
            found.append("piece")
        elif total < whole - FRAME and not (derived and total == 0):
            found.append("cut")
        if len({round(span[0] - first) // FRAME for first, _last, span in items}) > 1:
            found.append("split")
    spans = [span for _clip, _first, _last, span in shows]
    old = {clip.id: (clip.start_ms, clip.end_ms) for clip in before.clips}
    if _zoomed(before, after, source_id, low, high):
        found.append("zoom")
    for clip in after.clips:
        if clip.is_group or not clip.enabled or clip.source_id == source_id:
            continue
        over = [(max(start, clip.start_ms), min(end, clip.end_ms)) for start, end in spans
                if clip.start_ms < end - FRAME and start + FRAME < clip.end_ms]
        if not over:
            continue
        source, track = after.source(clip.source_id), after.track(clip.track_id)
        graphic = source.graphic
        name = (track.name or "").casefold()
        caption = name.startswith("caption") or name in KEPT_TRACKS
        if graphic is not None and graphic.kind == "text" and caption and graphic.emphasis_words:
            found.append("emphasis")
        if old.get(clip.id) == (clip.start_ms, clip.end_ms):
            continue  # It was there before (only something new or moved counts).
        if graphic is not None and graphic.kind != "adjustment" and not caption and not track.hidden:
            found.append("graphic")
        elif graphic is None and source.has_audio and not source.has_video and any(
                _audible(after, clip, start, end) for start, end in over):
            found.append("sound")
    return sorted(set(found))


# ----------------------------------------------------------------------------- the fixture
def protected_fixture():
    """(editor, refs): the commands' basic fixture (its own motion asset library), the title and the music taken
    away, and talk.mp4 3-6 s protected - shown by clip v1a at 3-6 s on the timeline."""
    editor, refs = command_fixtures.motion_assets()
    editor.remove_clips([refs["title"], refs["a1clip"]])
    editor.set_source_protected_ranges(refs["talk"], [[LOW, HIGH]])
    fresh = Editor(editor.project)
    fresh.motion_asset_library = editor.motion_asset_library
    return fresh, refs


def _audio(editor, name: str, sound_type: str = "") -> str:
    return editor.add_source(Source(new_id(), f"C:/cutroom-fixture/{name}", name, "Audio", 30000, False, True,
                                    sound_type=sound_type))


def _caption_setup(editor, refs):
    editor.insert_caption_template(motion_templates.default_caption(editor.project),
                                   [[3500, 5000, "Bismillah ar rahman ar raheem"],
                                    [7000, 9000, "Pray five times every single day"]])


def _graphic_setup(editor, refs):
    refs["box"] = editor.add_graphic(command_fixtures._factory("graphic", editor, refs, []), "v2", 8000, 1500,
                                     name="Words")


def _verse_hook_setup(editor, refs):
    editor.set_source_range(refs["talk"], 4000, 5000)  # A piece of the recitation marked for a cold open.


PUNCH = {"scale": [{"time_ms": 3500, "value": 1.0, "interpolation": "ease_in_out"},
                   {"time_ms": 3640, "value": 1.2, "interpolation": "hold"},
                   {"time_ms": 5000, "value": 1.0, "interpolation": "hold"}]}

# (name, command, setup, arguments(editor, refs), by hand, AI). Every command that places or moves something.
ROWS = [
    ("motion icon", "graphic.insert_motion_overlay", None,
     lambda e, r: {"preset": "icon_glow", "asset_id": "cutroom:test-star", "start_ms": 3500, "duration_ms": 1500},
     "refused", "refused"),
    ("light sweep", "graphic.insert_motion_overlay", None,
     lambda e, r: {"preset": "light_sweep", "start_ms": 3500, "duration_ms": 1500}, "refused", "refused"),
    ("word pop", "graphic.insert_motion_overlay", None,
     lambda e, r: {"preset": "text_pop", "text": "Sabr", "start_ms": 3500, "duration_ms": 1500},
     "refused", "refused"),
    ("motion title", "title.insert_motion", None,
     lambda e, r: {"payload": motion_templates.starter_title(e.project, "Lower Third"), "start_ms": 3500},
     "refused", "refused"),
    ("callout (template)", "callout.insert", None,
     lambda e, r: {"label": "Look", "x": 100.0, "y": 100.0, "shape": "arrow", "start_ms": 3500},
     "refused", "refused"),
    ("kinetic words (template)", "kinetic.insert", None,
     lambda e, r: {"text": "Every word", "personality": "pop", "duration_ms": 1500, "start_ms": 3500},
     "refused", "refused"),
    ("plain text", "graphic.add", None,
     lambda e, r: {"graphic": command_fixtures._factory("graphic", e, r, []), "track_id": "v2", "start_ms": 3500,
                   "duration_ms": 1500}, "owner", "refused"),
    ("text moved onto it", "clip.move", _graphic_setup,
     lambda e, r: {"clip_id": r["box"], "start_ms": 3500}, "owner", "refused"),
    ("key-word emphasis", "captions.emphasise", _caption_setup,
     lambda e, r: {"count": 1}, "kept out", "kept out"),
    ("punch-in", "effect.apply_preset", None,
     lambda e, r: {"clip_id": r["v1a"], "kind": "transform", "params": {}, "keyframes": PUNCH}, "owner", "refused"),
    ("zoom (transform)", "clip.transform", None,
     lambda e, r: {"clip_id": r["v1a"], "values": {"scale": 1.2}}, "owner", "refused"),
    ("cut inside", "timeline.extract_many", None, lambda e, r: {"ranges": [[4000, 4500]]}, "refused", "refused"),
    ("extract inside (In / Out)", "timeline.extract", None, lambda e, r: {"start_ms": 4000, "end_ms": 4500},
     "owner", "refused"),
    ("lift inside (In / Out)", "timeline.lift", None, lambda e, r: {"start_ms": 4000, "end_ms": 4500},
     "owner", "refused"),
    ("speed", "clip.speed", None, lambda e, r: {"clip_id": r["v1a"], "speed": 2.0}, "refused", "refused"),
    ("speed up a range", "timeline.speed_up_many", None,
     lambda e, r: {"ranges": [[3500, 4500]], "speed": 2.0}, "refused", "refused"),
    ("music", "clip.add", None,
     lambda e, r: {"source_id": r["music"], "track_id": "a2", "start_ms": 3000, "duration_ms": 3000},
     "owner", "refused"),
    ("sound effect", "clip.add", None,
     lambda e, r: {"source_id": _audio(e, "whoosh.wav", "effects"), "track_id": "a2", "start_ms": 3500,
                   "duration_ms": 1000}, "owner", "refused"),
    ("background nasheed", "audio.background_nasheed", None,
     lambda e, r: {"source_id": _audio(e, "nasheed.mp3", "music"), "phrase_ends_ms": [1500, 6000, 9000, 14000]},
     "kept out", "kept out"),
    ("insert inside (ripple)", "clip.insert", None,
     lambda e, r: {"source_id": r["photo"], "track_id": "v1", "position_ms": 4000}, "refused", "refused"),
    ("a verse piece as the hook", "clip.insert", _verse_hook_setup,
     lambda e, r: {"source_id": r["talk"], "track_id": "v1", "position_ms": 0}, "owner", "refused"),
    ("overwrite", "clip.overwrite", None,
     lambda e, r: {"source_id": r["photo"], "track_id": "v1", "position_ms": 4000}, "refused", "refused"),
    ("freeze frame", "clip.freeze_frame", None,
     lambda e, r: {"clip_id": r["v1a"], "position_ms": 4000,
                   "image_source": command_fixtures._factory("still", e, r, []), "hold_ms": 1500},
     "refused", "refused"),
    ("brand intro inside", "brand.insert_intro", None,
     lambda e, r: {"kit": command_fixtures.brand_kit_fixture(), "at_ms": 4000}, "refused", "refused"),
]


class ProtectedTableTests(unittest.TestCase):
    """Each command against the protected part, by hand and as an AI step."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        command_catalog.install_commands()
        cls.folder = tempfile.TemporaryDirectory(prefix="cutroom-protected-everywhere-")
        cls.rules = RuleStore(Path(cls.folder.name) / "vidu").effective(goal="polish", aspect="landscape")

    @classmethod
    def tearDownClass(cls):
        cls.folder.cleanup()

    def _row(self, row):
        name, command, setup, arguments, _hand, _ai = row
        editor, refs = protected_fixture()
        if setup is not None:
            setup(editor, refs)
            library = editor.motion_asset_library
            editor = Editor(editor.project)
            editor.motion_asset_library = library
        return editor, refs, command, arguments(editor, refs)

    def test_by_hand(self):
        for row in ROWS:
            name, hand = row[0], row[4]
            with self.subTest(name):
                editor, refs, command, args = self._row(row)
                before = editor.project
                spec = command_layer.get(command)
                try:
                    getattr(editor, spec.method)(**coerce(spec, command_layer.validate(spec, args)))
                except ValueError as error:
                    self.assertEqual(hand, "refused", f"{name}: refused ({error})")
                    self.assertIs(editor.project, before, "A refused command changes nothing")
                    self.assertTrue(any(word in str(error) for word in ("protected", "Protected")), str(error))
                    continue
                self.assertNotEqual(hand, "refused", f"{name}: it was not refused")
                self.assertIsNot(editor.project, before, f"{name}: the command did something")
                found = problems(before, editor.project, refs["talk"])
                if hand == "kept out":
                    self.assertEqual(found, [], f"{name}: kept out of the protected part")
                else:
                    self.assertTrue(found, f"{name}: the owner's own choice shows on the protected part")

    def test_as_an_ai_step(self):
        for row in ROWS:
            name, ai = row[0], row[5]
            with self.subTest(name):
                editor, refs, command, args = self._row(row)
                step = auto_plan.Step(command, args, f"Test: {name}")
                ctx = agent_runtime.Context(rules=self.rules)
                check = agent_runtime._check_context(editor.project, ctx, "polish")
                with mock.patch.object(Editor, "motion_asset_library", editor.motion_asset_library, create=True):
                    result, _judged = agent_runtime.validate_steps(editor.project, [step], ctx, check)
                if ai == "refused":
                    self.assertTrue(step.error, f"{name}: the AI step was not refused")
                    self.assertEqual(problems(editor.project, result, refs["talk"]), [])
                else:
                    self.assertEqual(step.error, "", f"{name}: {step.error}")
                    self.assertEqual(problems(editor.project, result, refs["talk"]), [], name)

    def test_every_placing_command_has_a_row(self):
        """A command added later that places something on the timeline gets a row here (or a reason below)."""
        covered = {row[1] for row in ROWS}
        placing = {"graphic.insert_motion_overlay", "title.insert_motion", "callout.insert", "kinetic.insert",
                   "counter.insert", "chart.insert", "map.insert", "template.insert", "graphic.add", "clip.move",
                   "clip.move_many", "captions.emphasise", "effect.apply_preset", "clip.transform",
                   "timeline.extract_many", "timeline.extract", "timeline.lift", "clip.speed", "clip.speed_ramp",
                   "timeline.speed_up_many", "clip.add", "audio.background_nasheed", "clip.insert",
                   "clip.overwrite", "clip.freeze_frame", "brand.insert_intro"}
        # The same checks as a row's command: the generators go through template.insert (Editor.insert_template),
        # extract / speed_ramp / move_many through the same Editor checks as their rows.
        same_as = {"counter.insert", "chart.insert", "map.insert", "template.insert", "clip.speed_ramp",
                   "clip.move_many"}
        self.assertEqual(placing - covered - same_as, set())
        for command in placing:
            self.assertIn(command, command_layer.REGISTRY, command)


def recitation_talk(seconds=120, protected=(40000, 52000), width=1920, height=1080, name="Bayan"):
    """A talk of ``seconds``: a sentence every 4 s with word timings, an Arabic recitation inside the protected
    range (its own words, so a moment could be found there), and a long pause at 80 s."""
    editor = Editor(Project.new(name))
    editor.set_sequence_settings(width=width, height=height, fps=30)
    lines = ["Do you know what patience means?", "It means to hold on when it is hard.", "But it is not silence.",
             "It is trust in what is coming.", "Think of a farmer and his seed.", "He waits for many months.",
             "And still he works every day.", "That is the lesson for all of us."]
    cues, words = [], []
    at, index = 0, 0
    while at < seconds * 1000 - 3500:
        inside = protected[0] - 500 <= at < protected[1]
        text = "بسم الله الرحمن الرحيم الحمد لله رب العالمين" if inside else lines[index % len(lines)]
        cues.append([at, at + 3500, text])
        step = 3500 // len(text.split())
        words += [[at + n * step, at + (n + 1) * step - 50, word] for n, word in enumerate(text.split())]
        index += 1
        at += 4000 if at + 4000 != 80000 else 7000
    source = Source(uuid.uuid4().hex, "talk.mp4", "talk.mp4", "Video", seconds * 1000, True, True, width, height,
                    30.0, transcript=cues, transcript_words=words, protected_ranges=[list(protected)])
    source_id = editor.add_source(source)
    editor.add_clip(source_id, "v1", start_ms=0, in_ms=0, duration_ms=seconds * 1000)
    editor.set_islamic_video("on")
    return editor, source_id


class BrainPlanTests(unittest.TestCase):
    """The edit brain's compiled plans (edit_compile) for every playbook, checked and applied as Complete Edit
    does (agent_runtime.validate_steps): nothing on the recitation."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        command_catalog.install_commands()
        cls.folder = tempfile.TemporaryDirectory(prefix="cutroom-protected-brain-")

    @classmethod
    def tearDownClass(cls):
        cls.folder.cleanup()

    def plan(self, project, words: str, goal: str, style: str = "", choices=None):
        base = auto_plan.plan_base(project, goal)
        brief = edit_brief.build_brief(base, edit_brief.parse_instruction(words))
        playbook = edit_compile.load_playbook(style or brief.style)
        chosen = choices(brief) if choices else edit_compile.default_choices(brief, playbook)
        made = edit_compile.compile_plan(base, brief, playbook, chosen, languages=["ur", "en"], islamic=True,
                                         goal=goal, instruction=brief.instruction)
        aspect = "vertical" if base.height > base.width else "landscape"
        rules = RuleStore(Path(self.folder.name) / f"vidu-{uuid.uuid4().hex[:6]}").effective(goal=goal,
                                                                                               aspect=aspect)
        ctx = agent_runtime.Context(rules=rules)
        check = agent_runtime._check_context(base, ctx, goal)
        compiled_alone = agent_runtime._apply(base, [auto_plan.Step(s.cmd, dict(s.args), s.reason) for s in
                                                     made.steps], {}, derived=goal in auto_plan.DERIVED_GOALS)
        checked, _judged = agent_runtime.validate_steps(base, made.steps, ctx, check)
        return base, made, compiled_alone, checked

    def test_every_playbook_keeps_off_the_recitation(self):
        for style in sorted(edit_compile.playbooks()):
            for size in ((1920, 1080), (1080, 1920)):
                with self.subTest(style=style, size=size):
                    editor, talk = recitation_talk(width=size[0], height=size[1])
                    base, made, alone, checked = self.plan(editor.project, "", "polish", style)
                    self.assertEqual(problems(base, checked, talk, 40000, 52000), [], made.notes)
                    self.assertEqual(problems(base, alone, talk, 40000, 52000), [],
                                     "The compiler alone keeps off it too")

    def test_choices_that_point_at_the_recitation_are_kept_off_it(self):
        """The model's answer is only IDs, but take the worst: every moment as hook and emphasis, every icon."""
        def everything(brief):
            choices = edit_compile.default_choices(brief, edit_compile.load_playbook(brief.style))
            ids = [moment.id for moment in brief.moments]
            choices.hook = ids[len(ids) // 2] if ids else choices.hook
            choices.emphasis = ids
            return choices
        editor, talk = recitation_talk(protected=(36000, 60000))
        base, made, alone, checked = self.plan(editor.project, "motion graphics", "polish", "motion_graphics",
                                               choices=everything)
        self.assertEqual(problems(base, checked, talk, 36000, 60000), [], made.notes)
        self.assertEqual(problems(base, alone, talk, 36000, 60000), [])

    def test_a_calm_bayan_keeps_the_recitation_whole_and_bare(self):
        editor, talk = recitation_talk(seconds=240, protected=(100000, 130000))
        base, made, alone, checked = self.plan(editor.project, "calm bayan", "polish", "calm_bayan")
        self.assertEqual(problems(base, checked, talk, 100000, 130000), [], made.notes)
        self.assertEqual(problems(base, alone, talk, 100000, 130000), [])
        self.assertLess(checked.duration_ms, base.duration_ms, "The long pause is shortened")

    def test_a_short_from_a_talk_with_recitation_has_it_whole_or_not_at_all(self):
        for words, protected in (("make a short, 30 seconds", (40000, 52000)),
                                 ("make a short, 45 seconds", (8000, 20000)),
                                 ("make a short, 60 seconds", (60000, 72000))):
            with self.subTest(words=words, protected=protected):
                editor, talk = recitation_talk(protected=protected)
                base, made, alone, checked = self.plan(editor.project, words, "daily_short")
                self.assertEqual(problems(base, checked, talk, *protected, derived=True), [], made.notes)
                self.assertEqual(problems(base, alone, talk, *protected, derived=True), [])


if __name__ == "__main__":
    unittest.main()
