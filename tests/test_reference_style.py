"""Reference analysis (OWNER_REQUESTS 109, capability register item 33): a style learned FROM REFERENCE VIDEOS reaches
the edit brain as a playbook and a motion look.

Before: Learn measured only the cut rhythm of reference videos (style_profiles), and the brain planned from a playbook
only when the owner taught a style in words (style_teacher); a style learned from videos never became a playbook.
Now style_references measures each reference (pace, graphics: how often, how long, where, how big, the card and word
colours, captions, punch-ins, the hook, the length), the measured style becomes a taught style (its playbook in
BRAIN's format, its motion look, a new version of the Learn style), "edit like <name>" finds it, the owner can correct
any line, and the brain follows it.

The references are made here with FFmpeg (no network, no owner data): textured "footage" cut every 1.5 s (every third
shot a flat navy stage), a maroon card with white words at the top for 1.6 s every 3 s (every third card yellow with
dark words: the accent), captions at the bottom that change every second, and in two of them a punch-in of 15 %.
"""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock
import uuid

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

import edit_brief
import edit_compile
import motion_look
import style_references as references
import style_teacher as teacher
from style_profiles import StyleProfileStore

ROOT = Path(__file__).resolve().parent.parent
SHOT_MS, HOLD_MS, EVERY_MS = 1500, 1600, 3000
CARD, WORDS, ACCENT, STAGE = "#7a1f2b", "#ffffff", "#ffd400", "#0d2232"
TEXTURES = [(9, 13, 110, 140), (17, 7, 150, 120), (11, 21, 128, 160), (23, 9, 100, 110)]
CAPTIONS = ["WE MUST STAY", "PATIENT ALWAYS", "IN EVERY TEST", "THANK ALLAH", "FOR HIS GIFTS", "EVERY DAY"]


def _ffmpeg(arguments, folder):
    subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", *arguments], cwd=folder, check=True,
                   stdin=subprocess.DEVNULL, timeout=300)


def make_reference(folder: Path, name: str, seconds: int, *, punch: bool = False) -> Path:
    """One reference video of the known style (540 x 960, 30 fps), made by FFmpeg in ``folder``."""
    width, height = 540, 960
    inputs, parts = [], []
    for index in range(int(seconds * 1000 // SHOT_MS)):
        if index % 3 == 2:
            parts.append(f"color=c=0x{STAGE[1:]}:s={width}x{height}:r=30:d={SHOT_MS / 1000},format=yuv420p[g{index}]")
            continue
        fx, fy, cb, cr = TEXTURES[index % len(TEXTURES)]
        texture = f"texture{index % len(TEXTURES)}.png"
        if not (folder / texture).exists():
            _ffmpeg(["-f", "lavfi", "-i", f"color=c=black:s={width}x{height}:d=1,format=yuv444p,geq=lum='60+35*sin(X/"
                     f"{fx})*sin(Y/{fy})+15*sin((X+Y)/37)':cb={cb}:cr={cr}", "-frames:v", "1", texture], folder)
        inputs += ["-loop", "1", "-framerate", "30", "-t", str(SHOT_MS / 1000), "-i", texture]
        source = len(inputs) // 8 - 1
        zoom = (f",split[p{index}][q{index}];[q{index}]crop=iw/1.15:ih/1.15,scale={width}:{height}[z{index}];"
                f"[p{index}][z{index}]overlay=enable='gte(t,1.1)'") if punch and index == 0 else ""
        parts.append(f"[{source}:v]format=yuv420p,setsar=1{zoom}[g{index}]")
    count = len(parts)
    graph = ";".join(parts) + ";" + "".join(f"[g{i}]" for i in range(count)) + f"concat=n={count}:v=1:a=0[base];"
    starts = [0.5 + k * EVERY_MS / 1000 for k in range(int(seconds * 1000 // EVERY_MS))]
    plain = "+".join(f"between(t,{s},{s + HOLD_MS / 1000})" for k, s in enumerate(starts) if k % 3 != 2)
    loud = "+".join(f"between(t,{s},{s + HOLD_MS / 1000})" for k, s in enumerate(starts) if k % 3 == 2) or "0"
    captions = ",".join(f"drawtext=fontfile=anton.ttf:text='{CAPTIONS[k % len(CAPTIONS)]}':fontsize=44:"
                        f"fontcolor=white:x=(w-tw)/2:y=780:enable='between(t,{k},{k + 1})'" for k in range(seconds))
    graph += (f"[base]drawbox=x=40:y=140:w=460:h=120:color=0x{CARD[1:]}:t=fill:enable='{plain}',"
              f"drawtext=fontfile=anton.ttf:text='PATIENCE':fontsize=64:fontcolor=white:x=(w-tw)/2:y=200-th/2:"
              f"enable='{plain}',drawbox=x=40:y=140:w=460:h=120:color=0x{ACCENT[1:]}:t=fill:enable='{loud}',"
              f"drawtext=fontfile=anton.ttf:text='GRATITUDE':fontsize=64:fontcolor=0x101214:x=(w-tw)/2:y=200-th/2:"
              f"enable='{loud}',{captions}[v]")
    _ffmpeg([*inputs, "-filter_complex", graph, "-map", "[v]", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset",
             "ultrafast", name], folder)
    return folder / name


def picture_project(duration=21000):
    from project import Editor, Project, Source
    editor = Editor(Project.new("Family"))
    editor.set_sequence_settings(width=1080, height=1920, fps=30)
    source = Source(uuid.uuid4().hex, "family.mp4", "family.mp4", "Video", duration, True, False, 1080, 1920, 30.0)
    editor.add_clip(editor.add_source(source), "v1", start_ms=0, in_ms=0, duration_ms=duration)
    return editor


def near(first: str, second: str, tolerance: float = 30.0) -> bool:
    return bool(first) and references.distance(first, second) <= tolerance


class PureTests(unittest.TestCase):
    """The measuring parts on made-up pictures (no FFmpeg)."""

    def test_word_boxes_join_into_lines_and_lines_into_one_graphic(self):
        boxes = [(10, 100, 40, 20), (58, 101, 50, 20), (12, 128, 90, 18), (10, 400, 60, 20)]
        blocks = references.lines_and_blocks(boxes)
        self.assertEqual(len(blocks), 2, "Two lines close together are one graphic; the far line another")
        self.assertEqual(blocks[0]["box"], [10, 100, 98, 46])
        self.assertEqual([line[4] for line in blocks[0]["lines"]], [2, 1], "The first line was two words")

    def test_a_zoom_a_flat_card_and_a_dissolve_are_told_apart(self):
        import cv2
        import numpy as np
        rows, cols = np.indices((171, 96)).astype(np.float32)
        before = 100 + 50 * np.sin(cols / 5) * np.sin(rows / 7)
        crop = before[11:160, 6:90]
        after = cv2.resize(crop, (96, 171), interpolation=cv2.INTER_LINEAR)
        scale, left = references.zoom_between(before, after)
        self.assertAlmostEqual(scale, 1.15, delta=0.04)
        self.assertLess(left, references.ZOOM_FIT)
        flat = np.full((171, 96), 30, np.float32)
        card = flat.copy()
        card[10:50, 10:86] = 120
        self.assertEqual(references.zoom_between(flat, card)[0], 1.0, "A card on a flat stage is no zoom")
        other = 200 - before
        self.assertAlmostEqual(references.blend_share(before, 0.5 * before + 0.5 * other, other), 0.5, delta=0.05)
        self.assertIsNone(references.blend_share(before, before, other), "A hard cut has no mixed sample")

    def test_colours_are_voted_and_a_dark_card_becomes_the_band(self):
        colour, share = references.colour_vote(["#7a1f2b", "#781d2a", "#ffd400", "#7b202c"])
        self.assertTrue(near(colour, CARD, 5))
        self.assertEqual(share, 0.75)
        palette = motion_look.measured_palette(stage=STAGE, card=CARD, text=WORDS, accent=ACCENT)
        self.assertEqual((palette["navy"], palette["paper"], palette["accent"], palette["stage"]),
                         (CARD, WORDS, ACCENT, STAGE))
        light = motion_look.measured_palette(card="#f4f1ea", text="#101214")
        self.assertEqual((light["paper"], light["ink"]), ("#f4f1ea", "#101214"))
        self.assertEqual(light["navy"], motion_look.CLEAN_CARDS.palette["navy"], "Not measured: the base look")

    def test_the_owner_s_words_set_where_the_text_sits_and_how_long_it_stays(self):
        taught = teacher.teach("titles at the top on the left, 12 graphics a minute, each title stays 2 seconds")
        value = taught.components["text"].value
        self.assertEqual((value["position"], value["side"], value["per_min"], value["hold_ms"]),
                         ("top", "left", 12, 2000))
        self.assertEqual(taught.components["text"].source, "your words")
        book = teacher.build_playbook("Mine", taught)
        self.assertEqual(book["budgets"]["graphics_per_min"], 12)
        self.assertEqual((book["timing"]["emphasis_ms"], book["placement"]["text_zone"]), (2000, "top"))
        # A breakdown saved before this part existed still opens (its text line keeps the base value).
        old = taught.to_dict()
        del old["components"]["text"]
        again = teacher.Breakdown.from_dict(old)
        self.assertEqual(again.components["text"].source, "base style")


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg is needed to make the reference videos")
class ReferenceVideoTests(unittest.TestCase):
    """Three references of one known style, measured once."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.temporary = tempfile.TemporaryDirectory(prefix="cutroom-reference-style-")
        cls.folder = Path(cls.temporary.name)
        shutil.copyfile(ROOT / "resources" / "fonts" / "Anton" / "Anton-Regular.ttf", cls.folder / "anton.ttf")
        cls.videos = [make_reference(cls.folder, "talk1.mp4", 12, punch=True),
                      make_reference(cls.folder, "talk2.mp4", 15, punch=True),
                      make_reference(cls.folder, "talk3.mp4", 12)]
        seen = []
        cls.result = references.learn(cls.videos, progress=lambda percent, words: seen.append((percent, words)))
        cls.progress = seen

    @classmethod
    def tearDownClass(cls):
        cls.temporary.cleanup()

    def setUp(self):
        looks = mock.patch.dict(motion_look.TAUGHT)  # A taught look is made findable; it never outlives a test.
        looks.start()
        self.addCleanup(looks.stop)
        self.data = Path(tempfile.mkdtemp(prefix="cutroom-reference-data-", dir=self.folder))

    def saved(self, name="Maroon Cards", instructions=""):
        return references.save(name, self.result, self.data, instructions=instructions)

    def test_each_reference_is_measured_as_it_was_made(self):
        self.assertEqual(sorted(self.result["per_video"]), ["talk1.mp4", "talk2.mp4", "talk3.mp4"])
        self.assertEqual(self.result["failures"], {})
        self.assertEqual(self.progress[-1][0], 100)
        for name, profile in self.result["per_video"].items():
            measured = profile["brain"]
            self.assertEqual(measured["shots"]["median_ms"], SHOT_MS, name)
            seconds = measured["duration_ms"] // 1000
            self.assertEqual(measured["shots"]["count"], seconds * 1000 // SHOT_MS,
                             f"{name}: a card coming in or going is not a cut, a punch-in is not a cut")
            graphics = measured["graphics"]
            self.assertEqual(graphics["count"], seconds * 1000 // EVERY_MS, name)
            self.assertAlmostEqual(graphics["hold_ms"], HOLD_MS, delta=300)
            self.assertEqual((graphics["zone"], graphics["side"]), ("top", "centre"))
            self.assertEqual(graphics["with_card"], 1.0)
            self.assertTrue(measured["captions"]["present"], name)
            self.assertEqual(measured["captions"]["zone"], "bottom")
            palette = measured["palette"]
            self.assertTrue(near(palette["card"], CARD), palette)
            self.assertTrue(near(palette["text"], WORDS), palette)
            self.assertTrue(near(palette["accent"], ACCENT), palette)
            self.assertTrue(near(palette["stage"], STAGE), palette)
            self.assertEqual(measured["hook"]["text_ms"], 500)
            punches = measured["zoom"]["punch_ms"]
            if name == "talk3.mp4":
                self.assertEqual(punches, [], "No punch-in was made in this one")
            else:
                self.assertEqual(len(punches), 1, name)
                self.assertAlmostEqual(measured["zoom"]["zoom_percent"], 15, delta=3)
        self.assertIn("graphics a minute", self.result["report"][0]["measured"])

    def test_a_showcase_is_measured_on_its_edited_panel_only(self):
        """Many real references show the raw clip small on the left and the edit large on the right: a crop box
        measures only the edit."""
        _ffmpeg(["-loop", "1", "-framerate", "30", "-t", "12", "-i", "texture0.png", "-i", "talk3.mp4",
                 "-filter_complex", "[0:v]scale=360:640,pad=360:960:0:160,format=yuv420p,setsar=1[raw];"
                 "[1:v]setsar=1[edit];[raw][edit]hstack=inputs=2[v]", "-map", "[v]", "-t", "12", "-c:v", "libx264",
                 "-pix_fmt", "yuv420p", "-preset", "ultrafast", "showcase.mp4"], self.folder)
        whole = references.measure_video(self.folder / "showcase.mp4")
        self.assertEqual(whole["graphics"]["side"], "right", "Without a crop the edit is only the right part")
        crop = {"x": 360 / 900, "y": 0.0, "w": 540 / 900, "h": 1.0}
        result = references.learn([self.folder / "showcase.mp4"], crops={"showcase.mp4": crop})
        edit = result["per_video"]["showcase.mp4"]["brain"]
        alone = self.result["per_video"]["talk3.mp4"]["brain"]
        self.assertEqual(edit["crop"], [360, 0, 540, 960])
        self.assertEqual((edit["width"], edit["height"]), (alone["width"], alone["height"]))
        self.assertEqual(edit["shots"]["count"], alone["shots"]["count"])
        self.assertEqual(edit["graphics"]["count"], alone["graphics"]["count"])
        self.assertEqual((edit["graphics"]["zone"], edit["graphics"]["side"]), ("top", "centre"))
        self.assertTrue(near(edit["palette"]["card"], CARD), edit["palette"])
        with self.assertRaises(references.ReferenceError):
            references.crop_box({"x": 0.99, "y": 0, "w": 0.5, "h": 1}, 900, 960)
        # The Learn dialog's showcase tick: the edited panel is found by itself (the part that moves).
        x, y, w, h = references.edited_panel(self.folder / "showcase.mp4")
        self.assertAlmostEqual(x, 360, delta=24)
        self.assertGreater(w, 480)
        self.assertGreater(h, 880)
        self.assertIsNone(references.edited_panel(self.videos[2]), "An ordinary video has no panel")
        found = references.learn([self.folder / "showcase.mp4"], showcase=True)["per_video"]["showcase.mp4"]
        self.assertEqual(found["brain"]["graphics"]["side"], "centre")
        from learn_panel import ReferencesDialog
        dialog = ReferencesDialog()
        self.assertFalse(dialog.showcase())
        dialog.showcase_box.setChecked(True)
        self.assertTrue(dialog.showcase())
        dialog.deleteLater()

    def test_the_measured_style_becomes_a_playbook_a_look_and_a_learn_version(self):
        from style_dna import pace_for_shot
        saved = self.saved()
        measured = saved["measured"]
        self.assertEqual(measured["videos"], 3)
        self.assertEqual(measured["graphics"]["per_min"], 20.0)
        book = edit_compile.load_playbook(saved["playbook"], self.data / "styles" / "playbooks")
        self.assertEqual(book["title"], "Maroon Cards")
        self.assertEqual(book["budgets"]["graphics_per_min"], 20, "As many graphics a minute as the references")
        self.assertEqual(book["budgets"]["punch_ins_per_min"], 4)
        self.assertAlmostEqual(book["timing"]["emphasis_ms"], HOLD_MS, delta=300)
        self.assertEqual(book["timing"]["card_ms"], book["timing"]["emphasis_ms"])
        self.assertEqual((book["placement"]["text_zone"], book["placement"]["text_side"]), ("top", "centre"))
        self.assertEqual(book["captions"]["position"], "lower")
        self.assertIn("card_scene", book["moves"])
        self.assertIn("punch_in", book["moves"])
        self.assertNotIn("icon_accent", book["moves"], "The references show no icons")
        self.assertEqual(book["reference"]["videos"], 3)
        library = teacher.TaughtStyles(self.data / "styles")
        look = library.look("Maroon Cards")
        self.assertTrue(near(look.palette["navy"], CARD) and near(look.palette["accent"], ACCENT))
        self.assertTrue(near(look.palette["paper"], WORDS) and near(look.palette["stage"], STAGE))
        self.assertAlmostEqual(look.type["headline"].size, 0.13, delta=0.03)
        # The brain's playbook names the style's own look, so its graphics take these colours.
        self.assertEqual(library.playbook("Maroon Cards")["look"]["motion_look"], "taught_maroon_cards")
        self.assertEqual(motion_look.look("taught_maroon_cards").palette["navy"], look.palette["navy"])
        self.assertEqual(motion_look.names(), list(motion_look.LOOKS), "Never listed with Cutroom's own looks")
        self.assertNotIn("taught_maroon_cards", motion_look.names())
        # A version of the Learn style: its references, the Style DNA pace of a 1.5 s shot, the measurements.
        store = StyleProfileStore(self.data / "style_profiles")
        self.assertEqual(len(store.versions("Maroon Cards")), 2)
        profile = store.active("Maroon Cards")["profile"]
        self.assertEqual(profile["kind"], "references")
        self.assertEqual(profile["reference_style"]["videos"], 3)
        self.assertEqual(store.style_dna("Maroon Cards")["pace"], pace_for_shot(SHOT_MS))
        self.assertEqual(sorted(store.references("Maroon Cards")["videos"]),
                         ["talk1.style.json", "talk2.style.json", "talk3.style.json"])
        # "Edit like Maroon Cards" in his words finds it.
        self.assertEqual(library.match("Isko Maroon Cards jaisa edit karo"), "Maroon Cards")
        rows = {row["key"]: row for row in teacher.rows(saved["breakdown"])}
        self.assertEqual(rows["text"]["sure"], "sure", "Three alike videos")
        self.assertIn("about 20 a minute", rows["text"]["value"])

    def test_his_words_win_and_any_line_can_be_corrected(self):
        saved = self.saved("Quiet Cards", instructions="text at the bottom, 10 graphics a minute")
        parts = saved["breakdown"].components
        self.assertEqual((parts["text"].value["position"], parts["text"].value["per_min"]), ("bottom", 10))
        self.assertEqual(parts["text"].source, "your words")
        self.assertEqual(parts["pace"].source, "reference video")
        library = teacher.TaughtStyles(self.data / "styles")
        self.assertEqual(library.playbook("Quiet Cards")["budgets"]["graphics_per_min"], 10)
        # A correction in the table (style_teacher.correct): a new version, the old one stays.
        fixed = teacher.correct(saved["breakdown"], "look", "cream cards on navy with a gold accent")
        again = library.save("Quiet Cards", fixed, profiles=StyleProfileStore(self.data / "style_profiles"))
        self.assertEqual(again["version"], 2)
        book = library.playbook("Quiet Cards")
        self.assertEqual(book["look"]["style"]["palette"]["paper"], teacher.COLOURS["cream"])
        self.assertEqual(book["look"]["style"]["palette"]["accent"], teacher.COLOURS["gold"])
        self.assertEqual(library.get("Quiet Cards", 1)["playbook"]["budgets"]["graphics_per_min"], 10)
        # Teach a Style can start again from the Learn style (the reference): every measured part comes back.
        profile = StyleProfileStore(self.data / "style_profiles").active("Quiet Cards")["profile"]
        retaught = teacher.teach("", reference=profile)
        self.assertEqual(retaught.components["text"].value["per_min"], 20)
        self.assertEqual(retaught.components["text"].source, "reference video")

    def test_the_brain_follows_the_measured_playbook(self):
        saved = self.saved()
        library = teacher.TaughtStyles(self.data / "styles")
        playbook = library.playbook("Maroon Cards")
        editor = picture_project()
        brief = edit_brief.build_brief(editor.project, edit_brief.parse_instruction("edit like Maroon Cards"))
        choices = edit_compile.default_choices(brief, playbook)
        made = edit_compile.compile_plan(editor.project, brief, playbook, choices, languages=["en"])
        slots = made.slots
        self.assertTrue(slots)
        self.assertLessEqual(len(slots), edit_compile.graphics_budget(playbook, made.duration_ms))
        hold = playbook["timing"]["emphasis_ms"]
        for slot in slots:
            if slot.move in ("emphasis_word", "card_scene", "title"):
                self.assertLessEqual(slot.end_ms - slot.start_ms, hold, slot)
        for first, second in zip(slots, slots[1:]):
            self.assertLessEqual(first.end_ms + playbook["budgets"]["min_gap_ms"], second.start_ms)
        self.assertNotIn("icon_accent", [slot.move for slot in slots])
        self.assertEqual([(step.cmd, step.error) for step in made.steps if step.error], [])
        import auto_plan
        auto_plan.apply_plan(editor, auto_plan.Plan("polish", "", made.steps), list(range(len(made.steps))))
        colours = set()
        from composition_data import checked_project
        for clip in editor.project.clips:
            graphic = getattr(editor.project.source(clip.source_id), "graphic", None)
            if graphic is not None and graphic.kind == "composition":
                for source in checked_project(graphic.composition).sources:
                    colours.update(value.lower() for value in (source.graphic.color, source.graphic.gradient_color)
                                   if value)
        card = saved["measured"]["palette"]["card"]
        self.assertIn(card, colours, "The graphics are drawn in the references' card colour")
        self.assertNotIn(motion_look.CLEAN_CARDS.palette["navy"], colours)

    def test_edit_like_the_style_s_name_plans_with_it(self):
        import agent_runtime
        self.saved()
        library = teacher.TaughtStyles(self.data / "styles")
        instruction = edit_brief.parse_instruction("edit like Maroon Cards")
        instruction.taught = library.match(instruction.text) or ""  # As Complete Edit's start question does.
        self.assertEqual(instruction.taught, "Maroon Cards")
        ctx = agent_runtime.Context(rules=[], placeholders={}, known=None, playbook="auto", instruction=instruction,
                                    styles_dir=str(self.data / "styles"))
        with mock.patch.object(agent_runtime, "prefetch_assets", return_value=[]):  # No asset download in a test.
            plan, trace = agent_runtime.run(None, picture_project().project, "polish", ctx)
        decisions = [line for step in trace.steps for line in step.decisions]
        self.assertIn("Style: Maroon Cards", decisions)
        self.assertTrue(plan.steps)
        self.assertEqual([step.error for step in plan.steps if step.error], [])

    def test_teach_a_style_measures_reference_videos_itself(self):
        from learn_panel import TeachStyleDialog
        store = StyleProfileStore(self.data / "style_profiles")
        dialog = TeachStyleDialog(store=store, folder=self.data / "styles")
        dialog.add_reference_videos([str(self.videos[0]), str(self.videos[2])])
        self.assertEqual(dialog.reference_videos(), [str(self.videos[0]), str(self.videos[2])])
        dialog.name.setText("From Two")
        breakdown = dialog.teach_now()
        dialog.show_breakdown(breakdown)
        self.assertEqual(breakdown.measured["videos"], 2)
        self.assertEqual(dialog.table.rowCount(), len(teacher.COMPONENTS))
        dialog.save()
        self.assertEqual(dialog.saved["playbook"], "taught_from_two")
        book = teacher.TaughtStyles(self.data / "styles").playbook("From Two")
        self.assertEqual(book["placement"]["text_zone"], "top")
        dialog.deleteLater()


if __name__ == "__main__":
    unittest.main()
