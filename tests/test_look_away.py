"""No cut on a glance at the notes (plan v2 B5, section 6.4 row 12): the rules_engine check "look_away" flags a
cut in a talk whose frames just beside it show the speaker turned away (the face's landmarks: the nose off the
middle of the eyes, or low towards the mouth) or the face gone while it showed a moment before - not a frontal
one; its fix moves the cut 0.3-1 s to where the speaker looks at the camera, only through a pause (never into a
word or a protected range). Vision gives the faces with landmarks (VisionStore.face_poses, vision.pose_finder) and
Auto Edit's critic gets them only when vision could look. Fake landmarks; no model file."""

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import command_catalog
import command_layer
import media_engine as engine
from project import Clip, Editor, Project, Source
import rules_engine
from rules_engine import Rule, STARTER, STARTER_IDS


def frontal(x=800.0, y=300.0, w=200.0, h=240.0):
    """A YuNet row facing the camera: eyes level, the nose between them, halfway down to the mouth."""
    return [x, y, w, h, x + 0.3 * w, y + 0.4 * h, x + 0.7 * w, y + 0.4 * h, x + 0.5 * w, y + 0.6 * h,
            x + 0.35 * w, y + 0.8 * h, x + 0.65 * w, y + 0.8 * h, 0.92]


def turned(x=800.0, y=300.0, w=200.0, h=240.0):
    """The same face turned to a side: the nose a quarter of the face's width off the middle of the eyes."""
    row = frontal(x, y, w, h)
    row[8] = x + 0.75 * w
    return row


def looking_down(x=800.0, y=300.0, w=200.0, h=240.0):
    row = frontal(x, y, w, h)
    row[9] = y + 0.78 * h   # The nose almost on the mouth's line.
    return row


def look_rule() -> Rule:
    return Rule.from_dict(next(item for item in STARTER if item["id"] == "starter.vision.look_away"))


def talk(words=None, protected=None):
    """A 20 s talk cut into two pieces: c1 shows 0-5 s, c2 shows 8-13 s right after it (a cut at 5 s)."""
    project = Project.new()
    project.width, project.height, project.fps = 1920, 1080, 25
    source = Source("s", "talk.mp4", "talk", "Video", 20000, True, True, 1920, 1080, 25)
    source.transcript_words = words if words is not None else [
        [1000, 1500, "hello"], [2000, 2600, "and"], [3000, 3600, "welcome"], [4100, 4400, "everyone"],
        [6200, 6700, "skipped"], [8300, 8800, "today"], [9000, 9500, "we"]]
    source.protected_ranges = protected or []
    project.sources = [source]
    project.clips = [Clip("c1", "s", "v1", 0, 0, 5000), Clip("c2", "s", "v1", 5000, 8000, 5000)]
    return Editor(project)


def poses(rule_of_time, calls=None):
    """ctx["face_poses"]: (source, [ms]) -> {ms: rows} from rule_of_time(ms) (None leaves a time unknown)."""
    def find(source, times):
        if calls is not None:
            calls.append(list(times))
        found = {}
        for ms in times:
            rows = rule_of_time(int(ms))
            if rows is not None:
                found[int(ms)] = rows
        return found
    return find


def glance(start, end, kind=turned):
    return poses(lambda ms: [kind()] if start <= ms <= end else [frontal()])


class FaceTurnTests(unittest.TestCase):
    def test_landmarks_give_the_turn_and_the_nod(self):
        turn, nod = rules_engine.face_turn(frontal())
        self.assertAlmostEqual(turn, 0.0)
        self.assertAlmostEqual(nod, 0.5)
        self.assertAlmostEqual(rules_engine.face_turn(turned())[0], 0.25)
        self.assertGreater(rules_engine.face_turn(looking_down())[1], 0.9)
        self.assertIsNone(rules_engine.face_turn([800, 300, 200, 240, 0.9]), "No landmarks: not known")
        rule = look_rule()
        self.assertFalse(rules_engine._turned(frontal(), rule))
        self.assertTrue(rules_engine._turned(turned(), rule))
        self.assertTrue(rules_engine._turned(looking_down(), rule))


class LookAwayCheckTests(unittest.TestCase):
    def test_the_starter_rule_is_a_self_check_that_reads_frames(self):
        self.assertIn("starter.vision.look_away", STARTER_IDS)
        self.assertIn("look_away", rules_engine.SELF_CHECKS)
        self.assertIn("look_away", rules_engine.CHECKS)
        self.assertIn("look_away", rules_engine.EXPENSIVE, "The validator's cheap pass does not read frames")
        self.assertIn("glance at the notes", rules_engine.WHY["look_away"])
        rules_engine.validate_rule(look_rule())

    def test_a_cut_on_a_turned_face_is_flagged_and_a_frontal_one_is_not(self):
        editor = talk()
        calls = []
        found = rules_engine.findings(editor.project, [look_rule()],
                                      {"face_poses": poses(lambda ms: [turned()] if 4600 <= ms <= 5000
                                                           else [frontal()], calls)})
        self.assertEqual([item.key for item in found], ["look:c1:out"])
        self.assertEqual(found[0].at_ms, 5000)
        self.assertIn("ends with the speaker looking away", found[0].text)
        self.assertIn(rules_engine.WHY["look_away"], found[0].text)
        self.assertIn("Move the cut 0.3 s earlier", found[0].text)
        self.assertIn(4880, calls[0], "The frame just before the out-point is looked at")
        self.assertIn(8120, calls[0], "... and the one just after the next in-point")
        facing = rules_engine.findings(editor.project, [look_rule()], {"face_poses": poses(lambda ms: [frontal()])})
        self.assertEqual(facing, [])

    def test_looking_down_at_the_start_of_a_piece_is_flagged(self):
        editor = talk()
        found = rules_engine.findings(editor.project, [look_rule()], {"face_poses": glance(8000, 8500, looking_down)})
        self.assertEqual([item.key for item in found], ["look:c2:in"])
        self.assertIn("starts with the speaker looking away", found[0].text)

    def test_a_face_that_is_gone_at_the_cut_counts(self):
        editor = talk()
        vanished = poses(lambda ms: [] if 4800 <= ms <= 5000 else [frontal()])
        self.assertEqual([item.key for item in rules_engine.findings(editor.project, [look_rule()],
                                                                       {"face_poses": vanished})], ["look:c1:out"])
        nobody = poses(lambda ms: [])   # Nobody in the picture at all: nobody to look away.
        self.assertEqual(rules_engine.findings(editor.project, [look_rule()], {"face_poses": nobody}), [])

    def test_unknown_frames_and_faces_without_landmarks_are_not_findings(self):
        editor = talk()
        self.assertEqual(rules_engine.findings(editor.project, [look_rule()],
                                               {"face_poses": poses(lambda ms: None)}), [])
        plain = poses(lambda ms: [[800, 300, 200, 240, 0.9]])
        self.assertEqual(rules_engine.findings(editor.project, [look_rule()], {"face_poses": plain}), [])

    def test_without_frames_it_says_so_once_and_finds_nothing(self):
        editor = talk()
        notes = []
        self.assertEqual(rules_engine.findings(editor.project, [look_rule()], {"notes": notes}), [])
        rules_engine.findings(editor.project, [look_rule()], {"notes": notes})
        self.assertEqual(len(notes), 1)
        self.assertIn("not checked", notes[0])

    def test_only_cuts_in_a_talk_and_in_the_changed_ranges(self):
        editor = talk(words=[])
        self.assertEqual(rules_engine.findings(editor.project, [look_rule()], {"face_poses": glance(4600, 5000)}),
                         [], "No transcript: not a talk")
        editor = talk()
        self.assertEqual(rules_engine.findings(editor.project, [look_rule()],
                                               {"face_poses": glance(4600, 5000), "changed": [(7000, 9000)]}), [])
        self.assertEqual(len(rules_engine.findings(editor.project, [look_rule()],
                                                   {"face_poses": glance(4600, 5000), "changed": [(4000, 6000)]})), 1)


class LookAwayFixTests(unittest.TestCase):
    def apply(self, editor, steps):
        from command_args import coerce
        command_catalog.install_commands()
        for step in steps:
            spec = command_layer.get(step["cmd"])
            getattr(editor, spec.method)(**coerce(spec, command_layer.validate(spec, step["args"])))

    def test_the_fix_moves_the_cut_to_where_he_looks_at_the_camera(self):
        editor = talk()
        rule = look_rule()
        ctx = {"face_poses": glance(4600, 5000)}
        found = rules_engine.findings(editor.project, [rule], ctx)
        steps = rules_engine.fixes(editor.project, found, [rule], ctx)
        self.assertEqual(len(steps), 1, steps)
        self.assertEqual(steps[0]["cmd"], "clip.ripple_trim")
        self.assertEqual(steps[0]["args"], {"clip_id": "c1", "new_in": 0, "new_out": 4700})
        self.assertIn("looks at the camera", steps[0]["reason"])
        self.assertEqual(steps[0]["rule_id"], rule.id)
        self.apply(editor, steps)
        self.assertEqual(editor.project.clip("c1").duration_ms, 4700)
        self.assertEqual(editor.project.clip("c2").start_ms, 4700, "A ripple: nothing is left as a gap")
        self.assertEqual(rules_engine.findings(editor.project, [rule], ctx), [])

    def test_the_fix_moves_later_through_the_pause_when_earlier_still_looks_away(self):
        editor = talk()
        rule = look_rule()
        ctx = {"face_poses": glance(4000, 5000)}
        found = rules_engine.findings(editor.project, [rule], ctx)
        self.assertIn("Move the cut 0.3 s later", found[0].text)
        steps = rules_engine.fixes(editor.project, found, [rule], ctx)
        self.assertEqual(steps[0]["args"]["new_out"], 5300, "0.3-0.5 s earlier he still looks away, and more "
                                                            "would cut into 'everyone'")

    def test_no_fix_through_a_protected_range(self):
        editor = talk(protected=[[5000, 7000]])
        rule = look_rule()
        ctx = {"face_poses": glance(4000, 5000)}
        found = rules_engine.findings(editor.project, [rule], ctx)
        self.assertEqual(len(found), 1)
        self.assertIn("check this cut by eye", found[0].text)
        self.assertEqual(rules_engine.fixes(editor.project, found, [rule], ctx), [])

    def test_no_fix_through_a_word(self):
        words = [[1000, 1500, "hello"], [4100, 4400, "everyone"], [5050, 5800, "skipped"], [8300, 8800, "today"]]
        editor = talk(words=words)
        rule = look_rule()
        ctx = {"face_poses": glance(4000, 5000)}
        found = rules_engine.findings(editor.project, [rule], ctx)
        self.assertEqual(len(found), 1)
        self.assertEqual(rules_engine.fixes(editor.project, found, [rule], ctx), [],
                         "Later would bring back the word 'skipped', earlier would cut 'everyone'")

    def test_both_ends_of_a_piece_move_in_one_step(self):
        editor = talk()
        editor.project.clips.append(Clip("c3", "s", "v1", 10000, 15000, 3000))
        rule = look_rule()
        ctx = {"face_poses": poses(lambda ms: [turned()] if 8000 <= ms <= 8200 or 12700 <= ms <= 13000
                                   else [frontal()])}
        found = rules_engine.findings(editor.project, [rule], ctx)
        self.assertEqual(sorted(item.key for item in found), ["look:c2:in", "look:c2:out"])
        steps = [step for step in rules_engine.fixes(editor.project, found, [rule], ctx)
                 if step["args"]["clip_id"] == "c2"]
        self.assertEqual(len(steps), 1)
        self.assertEqual((steps[0]["args"]["new_in"], steps[0]["args"]["new_out"]), (7700, 12700))


class CriticWiringTests(unittest.TestCase):
    """Auto Edit's critic gets the face poses only when vision could look at faces."""

    def run_look(self, seen):
        import agent_runtime
        captured = {}
        with mock.patch.object(agent_runtime, "_vision", return_value=(seen, None, "")), \
                mock.patch.object(agent_runtime, "critic", side_effect=lambda o, r, c, ctx: captured.update(ctx) or []):
            agent_runtime.look(None, None, mock.Mock(vision_store=None), {}, None)
        return captured

    def test_the_poses_are_in_the_critics_context_when_faces_were_looked_for(self):
        self.assertTrue(callable(self.run_look(mock.Mock(faces_available=True, notes=[])).get("face_poses")))

    def test_no_poses_without_faces_or_pictures(self):
        self.assertNotIn("face_poses", self.run_look(mock.Mock(faces_available=False, notes=[])))
        self.assertNotIn("face_poses", self.run_look(None))


class LandmarkDetector:
    """Every white blob is a face, with landmarks of a frontal face inside its box."""

    def __init__(self, model, size):
        self.size = size

    def detect(self, frame):
        import cv2
        import numpy as np
        mask = (frame[:, :, 0] > 200).astype(np.uint8)
        count, _labels, stats, _centres = cv2.connectedComponentsWithStats(mask)
        rows = [frontal(float(x), float(y), float(w), float(h)) for x, y, w, h, area in stats[1:count] if area >= 50]
        return len(rows), (np.array(rows, dtype=np.float32) if rows else None)


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg needed")
class VisionPoseTests(unittest.TestCase):
    def test_face_poses_keep_the_landmarks_in_file_pixels(self):
        import tracking
        import vision
        if not tracking.available():
            self.skipTest("OpenCV needed")
        with tempfile.TemporaryDirectory(prefix="cutroom_look_away_") as folder:
            video = Path(folder) / "face.mp4"
            graph = ("color=c=black:s=1280x720:r=10:d=2[bg];color=c=white:s=200x240:r=10:d=2[f];"
                     "[bg][f]overlay=x=400:y=200,format=yuv420p")
            subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", "-filter_complex", graph, "-c:v",
                            "libx264", "-qp", "0", str(video)], check=True, capture_output=True, timeout=60,
                           **engine._process_options())
            store = vision.VisionStore(Path(folder) / "data", detector_factory=LandmarkDetector)
            found = store.face_poses(video, [500, 1000])
            self.assertEqual(sorted(found), [500, 1000])
            row = found[500][0]
            self.assertEqual(len(row), 15)
            self.assertLessEqual(abs(row[0] - 400), 6, row)
            self.assertLessEqual(abs(row[2] - 200), 8, row)
            self.assertAlmostEqual(rules_engine.face_turn(row)[0], 0.0, delta=0.02)
            self.assertTrue((Path(folder) / "data" / "vision" / "poses").is_dir(), "Cached")
            source = Source("s", str(video), "face", "Video", 2000, True, False, 1280, 720, 10)
            find = vision.pose_finder(store)
            self.assertEqual(find(source, [500])[500], found[500])
            self.assertEqual(find(Source("x", str(Path(folder) / "gone.mp4"), "gone", "Video", 2000, True, False,
                                         1280, 720, 10), [500]), {})


if __name__ == "__main__":
    unittest.main()
