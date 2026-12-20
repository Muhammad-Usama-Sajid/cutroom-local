"""Edit a Bayan with the edit brain (helper BAYAN; the owner's request 109, register items 28 and 32).

A Bayan is an Urdu talk with Quran recitation inside it. Complete Edit plans it through the brain (agent_runtime
.playbook_run: the brief, the Calm Bayan playbook, Cutroom's own choices when no model answers) and applies it as
one edit. Checked here like an editor would check it:
- the talk is cleaned: the long pause is shortened, every word stays whole;
- captions in Urdu Nastaliq, readable lines, inside the platform's safe area, none over the recitation;
- the recitation is whole, at its own speed, with nothing over it (no graphic, zoom, music or sound);
- no music is added to the Islamic video;
- chapters can be made from the edited talk (YouTube's rules: three or more), never inside the recitation, with
  titles from its topic words - never from small Urdu words like "ہوگا" or "ایسا".
The chapter fixes (chapters.py) fail on the old code. No network, no model, no media files.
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
import chapters
import command_catalog
import edit_brief
from project import Editor, Project, Source
from rules_engine import RuleStore
import shorts_finder as sf
from tests.test_protected_everywhere import problems

RECITATION = (60000, 84000)
PAUSE_AT = 120000            # A 3.5 s pause before this sentence.
TOPICS = [  # Three topics, each said over and over (a real Bayan repeats its key words).
    ["صبر ایک بڑی نعمت ہے", "صبر کرنے والوں کے ساتھ اللہ ہے", "مصیبت میں صبر ہوگا تو اجر ملے گا",
     "ایسا صبر ہی اصل صبر ہے"],
    ["نماز دین کا ستون ہے", "نماز وقت پر پڑھنی چاہیے", "جو نماز قائم کرے گا وہ کامیاب ہوگا",
     "ایسی نماز دل کو سکون دیتی ہے"],
    ["والدین کی خدمت جنت کا راستہ ہے", "والدین کا ادب کرو", "والدین کی دعا ہوں تو کام آسان ہوگا",
     "ایسے والدین اللہ کی نعمت ہیں"],
]


def urdu_bayan(seconds=240):
    """A 4 min Urdu Bayan on a 1920 x 1080 timeline: a sentence every 4 s (three topics, 80 s each), a recitation
    from 60 to 84 s (protected, Arabic words), a long pause before 120 s; word timings for every sentence."""
    editor = Editor(Project.new("Bayan"))
    editor.set_sequence_settings(width=1920, height=1080, fps=30)
    cues, words = [], []
    at, index = 0, 0
    while at < seconds * 1000 - 3500:
        if RECITATION[0] - 500 <= at < RECITATION[1]:
            text = "بسم الله الرحمن الرحيم الحمد لله رب العالمين"
        else:
            topic = TOPICS[min(len(TOPICS) - 1, at // 80000)]
            text = topic[index % len(topic)]
            index += 1
        cues.append([at, at + 3500, text])
        step = 3500 // len(text.split())
        words += [[at + n * step, at + (n + 1) * step - 60, word] for n, word in enumerate(text.split())]
        at += 7500 if at + 4000 == PAUSE_AT else 4000
    source = Source(uuid.uuid4().hex, "bayan.mp4", "bayan.mp4", "Video", seconds * 1000, True, True, 1920, 1080,
                    30.0, transcript=cues, transcript_words=words, protected_ranges=[list(RECITATION)])
    talk = editor.add_source(source)
    editor.add_clip(talk, "v1", start_ms=0, in_ms=0, duration_ms=seconds * 1000)
    editor.set_islamic_video("on")
    return editor, talk


class ChapterTests(unittest.TestCase):
    """chapters.py: a short Bayan whose topics change close together still gets its chapters, named by its topic
    words. Both fail on the old code (a 5 min Bayan of the golden media got no chapters; another was titled
    "ہوگا، ہوں اور ایسا" - "will be, am and such")."""

    def sentences(self, count=28, every=10500):
        return [sf.Sentence(index * every, index * every + 9000, f"Sentence number {index} about patience.")
                for index in range(count)]

    def test_topics_close_together_still_make_three_chapters(self):
        sentences = self.sentences()
        duration = sentences[-1].end_ms + 1000                     # About 5 minutes: at most three chapters.
        boundaries = {2: 0.13, 16: 0.10, 19: 0.19}                 # 31.5 s, 178.5 s and 210 s: two are 31.5 s apart
        with mock.patch.object(sf, "topic_boundaries", return_value=boundaries):
            found = chapters.chapters(sentences, duration)
        self.assertEqual([item.start_ms for item in found], [0, 31500, 210000])
        self.assertTrue(all(later.start_ms - earlier.start_ms >= chapters.CHAPTER_MIN_MS
                            for earlier, later in zip(found, found[1:])), "YouTube's 10 s rule")

    def test_the_wide_spacing_is_still_first_choice(self):
        sentences = self.sentences(count=60)
        duration = sentences[-1].end_ms + 1000
        boundaries = {9: 0.3, 11: 0.25, 30: 0.2, 45: 0.15}
        with mock.patch.object(sf, "topic_boundaries", return_value=boundaries):
            found = chapters.chapters(sentences, duration)
        starts = [item.start_ms for item in found]
        self.assertEqual(starts[0], 0)
        self.assertNotIn(126000, starts, "Two chapters 21 s apart are not both taken while others fit")

    def test_titles_never_use_small_urdu_words(self):
        spans = [(0, 40000), (40000, 80000)]
        lines = ["یہ ہوگا ایسا ہوں صبر صبر نعمت", "ایسا ہوگا ہوں صبر اجر", "یہ ہوگا ایسا ہوں نماز نماز سکون",
                 "ایسا ہوگا ہوں نماز ستون"]
        sentences = [sf.Sentence(index * 20000, index * 20000 + 15000, text) for index, text in enumerate(lines)]
        titles = chapters.topic_titles(spans, sentences)
        for title in titles:
            for small in ("ہوگا", "ایسا", "ہوں"):
                self.assertNotIn(small, title, titles)
        self.assertIn("صبر", titles[0])
        self.assertIn("نماز", titles[1])


class BayanEditTests(unittest.TestCase):
    """The whole brain edit of an Urdu Bayan with the rules planner (no model), checked like an editor would."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        command_catalog.install_commands()
        cls.folder = tempfile.TemporaryDirectory(prefix="cutroom-bayan-edit-")
        editor, cls.talk = urdu_bayan()
        cls.base = editor.project
        rules = RuleStore(Path(cls.folder.name) / "vidu").effective(goal="polish", aspect="landscape")
        ctx = agent_runtime.Context(rules=rules, placeholders={}, known=None, playbook="auto",
                                    instruction=edit_brief.parse_instruction("calm bayan"), languages=["ur", "en"])
        with mock.patch.dict(os.environ, {"CUTROOM_DATA_DIR": str(Path(cls.folder.name) / "data")}):
            cls.plan, _trace = agent_runtime.run(None, cls.base, "polish", ctx)
        cls.result = agent_runtime._apply(cls.base, [step for step in cls.plan.steps if not step.error], {})

    @classmethod
    def tearDownClass(cls):
        cls.folder.cleanup()

    def captions(self):
        tracks = {track.id for track in self.result.tracks if track.name.casefold().startswith("caption")}
        return [(clip, self.result.source(clip.source_id).graphic) for clip in self.result.clips
                if clip.track_id in tracks]

    def test_it_is_a_calm_bayan_and_every_step_applies(self):
        self.assertIn("Calm Bayan", self.plan.summary)
        self.assertEqual([(step.cmd, step.error) for step in self.plan.steps if step.error], [])

    def test_the_talk_is_cleaned_and_the_words_stay_whole(self):
        self.assertLess(self.result.duration_ms, self.base.duration_ms - 2000, "The 3.5 s pause is shortened")
        words = [(start, end) for start, end, _word in self.base.source(self.talk).transcript_words]
        for clip in self.result.clips:
            if clip.source_id != self.talk:
                continue
            for edge in (clip.in_ms, clip.in_ms + clip.duration_ms):
                if 0 < edge < self.base.duration_ms:
                    self.assertFalse(any(start < edge < end for start, end in words), f"A cut inside a word {edge}")

    def test_the_recitation_is_whole_and_bare(self):
        self.assertEqual(problems(self.base, self.result, self.talk, *RECITATION), [])
        added = [clip for clip in self.result.clips if clip.id not in {item.id for item in self.base.clips}]
        for clip in added:
            source = self.result.source(clip.source_id)
            self.assertFalse(source.has_audio and not source.has_video and source.graphic is None,
                             f"No music or sound is added to an Islamic video: {source.name}")

    def test_captions_are_urdu_readable_inside_the_safe_area_and_off_the_recitation(self):
        captions = self.captions()
        self.assertGreater(len(captions), 20, "Captions for the talk")
        shown = [clip for clip in self.result.clips if clip.source_id == self.talk]
        start = min(clip.start_ms + (RECITATION[0] - clip.in_ms) for clip in shown
                    if clip.in_ms <= RECITATION[0] < clip.in_ms + clip.duration_ms)
        end = start + RECITATION[1] - RECITATION[0]
        width, height = self.result.width, self.result.height
        for clip, graphic in captions:
            self.assertIn("Nastaliq", graphic.font_family, "Urdu captions in Nastaliq")
            self.assertFalse(clip.start_ms < end and start < clip.end_ms, f"A caption over the recitation: "
                             f"{graphic.text}")
            self.assertGreaterEqual(clip.duration_ms, 700, graphic.text)
            self.assertLessEqual(len(graphic.text) / (clip.duration_ms / 1000), 20, f"Readable: {graphic.text}")
            self.assertTrue(graphic.x >= 0.05 * width and graphic.x + graphic.width <= 0.95 * width, graphic.text)
            self.assertTrue(graphic.y >= 0.5 * height and graphic.y + graphic.height <= 0.95 * height, graphic.text)

    def test_chapters_follow_the_talk_and_skip_the_recitation(self):
        found = chapters.from_project(self.result)
        self.assertGreaterEqual(len(found), 3, [item.as_dict() for item in found])
        shown = [clip for clip in self.result.clips if clip.source_id == self.talk]
        start = min(clip.start_ms + (RECITATION[0] - clip.in_ms) for clip in shown
                    if clip.in_ms <= RECITATION[0] < clip.in_ms + clip.duration_ms)
        for item in found:
            self.assertFalse(start < item.start_ms < start + RECITATION[1] - RECITATION[0], item)
            for small in ("ہوگا", "ایسا", "ایسی", "ایسے", "ہوں"):
                self.assertNotIn(small, item.title.split("، ")[0].split(" اور "), item.title)


class Seen:
    """A small stand-in for vision.Observations: faces and the graphic boxes vision reads at the sampled times."""

    def __init__(self, project, faces: dict):
        import vision
        self.faces, self.faces_available, self.notes = dict(faces), True, []
        self.graphics = {at: vision.graphic_boxes(project, at) for at in faces}

    def times(self):
        return sorted(self.faces)


class LayoutFaceTests(unittest.TestCase):
    """The face check reads what a stage or a speaker layout really draws (helper PRESETS' layouts, 16 Nov): the
    speaker's face in the layout's window is not covered; a face under the stage, words or a real graphic is."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        command_catalog.install_commands()
        from rules_engine import STARTER, Rule
        cls.rule = Rule.from_dict(next(item for item in STARTER if item["action"].get("check") == "faces"))

    def setUp(self):
        self.editor = Editor(Project.new("Bayan"))
        self.editor.set_sequence_settings(width=1920, height=1080, fps=30)
        talk = self.editor.add_source(Source(uuid.uuid4().hex, "C:/cutroom-fixture/speaker.mp4", "speaker.mp4",
                                             "Video", 10000, True, True, 1920, 1080, 30.0))
        self.clip = self.editor.add_clip(talk, "v1", start_ms=0, in_ms=0, duration_ms=10000)

    def found(self, faces: dict) -> list:
        import rules_engine
        ctx = {"vision": Seen(self.editor.project, faces), "notes": []}
        return [finding.key for finding in rules_engine.findings(self.editor.project, [self.rule], ctx)]

    def stage(self):
        import rules_engine
        clip = next(clip for clip in self.editor.project.clips if clip.track_id != "v1")
        (hole,) = rules_engine.layout_holes(self.editor.project, clip)
        return clip.id, hole

    def test_the_speaker_s_face_in_the_layout_window_is_not_covered(self):
        for layout in ("speaker_circle", "speaker_side"):
            with self.subTest(layout):
                self.setUp()
                self.editor.speaker_layout(self.clip, layout, start_ms=2000, duration_ms=4000, text="صبر کا پھل")
                stage, (x, y, w, h) = self.stage()
                face = (x + 0.3 * w, y + 0.25 * h, 0.4 * w * 0.8, 0.4 * h * 0.8)   # Inside the window.
                self.assertEqual(self.found({4000: [face]}), [], "The speaker shows through the window")
                import rules_engine
                seen = Seen(self.editor.project, {4000: [face]})  # Vision giving the stage its whole-frame box.
                seen.graphics[4000] = [*seen.graphics[4000], (stage, (0.0, 0.0, 1920.0, 1080.0), "graphic")]
                self.assertEqual(rules_engine.findings(self.editor.project, [self.rule], {"vision": seen,
                                                                                         "notes": []}), [])

    def test_a_face_under_the_stage_or_a_real_graphic_is_still_covered(self):
        self.editor.speaker_layout(self.clip, "speaker_circle", start_ms=2000, duration_ms=4000, text="صبر کا پھل")
        stage, (x, y, w, h) = self.stage()
        outside = (1500.0, 700.0, 200.0, 260.0) if x < 960 else (100.0, 700.0, 200.0, 260.0)
        self.assertEqual(self.found({4000: [outside]}), [f"face:{stage}"], "A face the stage hides is covered")
        from effects import Graphic
        inside = (x + 0.3 * w, y + 0.25 * h, 0.3 * w, 0.4 * h)
        words = self.editor.add_graphic(Graphic(kind="text", text="Label", x=inside[0], y=inside[1] + 20,
                                                width=inside[2], height=80), self.editor.add_track("Video"), 3000,
                                        2000, name="Label")
        self.assertEqual(self.found({4000: [inside]}), [f"face:{words}"], "A text on the speaker's face")

    def test_an_overlay_covers_only_what_it_draws_and_a_full_stage_is_a_cut_away(self):
        words = self.editor.insert_motion_overlay("text_pop", start_ms=1000, duration_ms=3000, text="Sabr",
                                                  x=0.2, y=0.2)["clip_id"]
        self.assertEqual(self.found({2500: [(1300.0, 500.0, 220.0, 300.0)]}), [], "Words far from the face")
        near = self.found({2500: [(300.0, 150.0, 200.0, 200.0)]})
        self.assertEqual(near, [f"face:{words}"], "Words on the face")
        self.editor.insert_motion_overlay("grid_stage", start_ms=6000, duration_ms=2000, text="Lesson one")
        self.assertEqual(self.found({7000: [(80.0, 80.0, 160.0, 200.0)]}), [],
                         "A full-screen stage replaces the picture for a moment: no graphic on a face")


if __name__ == "__main__":
    unittest.main()
