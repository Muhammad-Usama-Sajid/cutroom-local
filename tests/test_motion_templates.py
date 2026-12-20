"""Motion templates and the three V2 section 12 acceptance projects.

Templates (motion titles, transitions, captions) were implemented without
tests. These checks cover validation, one-undo instantiation, independent
copies, versioned preset storage, Urdu/Arabic/English captions, and three
acceptance projects that must survive save/reopen and export:
 A. animated title with custom easing,
 B. masked, parented vector + text scene,
 C. transition with motion blur.
"""

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from effects import Graphic, new_effect
import media_engine as engine
from motion_templates import default_caption, starter_title, validate
from preset_store import PresetStore
from project import Clip, Editor, Project


def reopen(project):
    return Project.from_dict(json.loads(json.dumps(project.to_dict())))


def decoded_seconds(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                         capture_output=True, text=True, timeout=60, **engine._process_options()).stdout
    return float(out.strip())


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg needed")
class MotionTemplateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-templates-")
        cls.root = Path(cls.directory.name)
        for name, color in (("a", "red"), ("b", "blue")):
            subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-f", "lavfi", "-i", f"color=c={color}:s=96x64:r=30:d=4",
                            "-f", "lavfi", "-i", "sine=frequency=500:duration=4", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                            "-c:a", "aac", "-shortest", str(cls.root / f"{name}.mp4")],
                           check=True, capture_output=True, timeout=60, **engine._process_options())

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def base(self):
        project = Project.new()
        project.width, project.height, project.fps = 96, 64, 30
        return Editor(project)

    def test_validation_rejects_malformed_templates(self):
        for kind, payload in (("transition", {"style": "spin", "duration_ms": 500, "curve": [0, 0, 1, 1], "audio": True}),
                              ("transition", {"style": "dissolve", "duration_ms": 0, "curve": [0, 0, 1, 1], "audio": True}),
                              ("caption", {"graphic": {"kind": "rectangle"}, "effects": []}),
                              ("motion_title", {"project": {}}), ("nonsense", {})):
            with self.assertRaises(ValueError, msg=kind):
                validate(kind, payload)

    def test_starter_titles_insert_as_independent_one_undo_copies_and_store_versioned(self):
        editor = self.base()
        for style in ("Lower Third", "Quote Card", "Vertical Caption"):
            payload = starter_title(editor.project, style)
            validate("motion_title", payload)
            depth = len(editor._undo)
            first = editor.insert_motion_title(payload, 0)
            second = editor.insert_motion_title(payload, 0)
            self.assertEqual(len(editor._undo), depth + 2, "Each insert is one undo step")
            sources = [editor.project.source(editor.project.clip(c).source_id) for c in (first, second)]
            self.assertNotEqual(sources[0].graphic.composition["id"], sources[1].graphic.composition["id"],
                                "Instances are independent copies, never live links")
        store = PresetStore(self.root / "presets")
        preset_id = store.save_preset("motion_title", "Lower third", starter_title(editor.project, "Lower Third"))
        loaded = store.load_preset(preset_id)
        self.assertEqual(loaded.kind, "motion_title")
        validate("motion_title", loaded.payload)
        self.assertEqual(reopen(editor.project).to_dict(), editor.project.to_dict())

    def test_caption_template_urdu_arabic_english_and_bad_cues(self):
        editor = self.base()
        payload = default_caption(editor.project)
        cues = [(0, 1000, "Hello"), (1000, 2000, "سلام دنیا"), (2000, 3000, "مرحبا بالعالم")]
        created = editor.insert_caption_template(payload, cues)
        self.assertEqual(len(created), 3)
        texts = [editor.project.source(editor.project.clip(c).source_id).graphic.text for c in created]
        self.assertEqual(texts, [text for _s, _e, text in cues])
        frame = engine.render_frame(editor.project, 1500, self.root / "caption.png")
        self.assertGreater(frame.stat().st_size, 0)
        with self.assertRaises(ValueError):
            editor.insert_caption_template(payload, [(500, 100, "backwards")])

    def test_acceptance_a_animated_title_with_custom_easing(self):
        editor = self.base()
        payload = starter_title(editor.project, "Lower Third")
        clip_id = editor.insert_motion_title(payload, 0)
        transform = editor.add_effect(clip_id, "transform")
        editor.set_keyframe(clip_id, transform, "x", 0, -40.0, "cubic", curve=[.1, .7, .2, 1.0])
        editor.set_keyframe(clip_id, transform, "x", 1500, 0.0)
        project = reopen(editor.project)
        self.assertEqual(project.clip(clip_id).effects[-1].keyframes["x"][0].curve, [.1, .7, .2, 1.0])
        output = engine.render_project(project, self.root / "acceptance-a.mp4")
        self.assertAlmostEqual(decoded_seconds(output), project.duration_ms / 1000, delta=.1)

    def test_acceptance_b_masked_parented_vector_and_text_scene(self):
        editor = self.base()
        source = engine.probe_media(self.root / "a.mp4")
        editor.add_source(source)
        editor.add_clip(source.id, "v1", 0, 0, 2000)
        upper = editor.add_track("Video")
        upper = editor.project.tracks[-1].id if not isinstance(upper, str) else upper
        path = editor.add_graphic(Graphic(kind="path", text="", x=10, y=10, width=60, height=40,
                                          path_points=[[0, 0, 0, 0, .3, 0], [1, 1, .7, 1, 1, 1]], color="#ffffff"),
                                  upper, 0, 2000, "Path")
        top = editor.add_track("Video")
        top = editor.project.tracks[-1].id if not isinstance(top, str) else top
        text = editor.add_graphic(Graphic(text="سلام Title"), top, 0, 2000, "Text")
        group = editor.create_layer_group("Scene", [path, text])
        mask = editor.add_effect(path, "mask")
        editor.update_effect(path, mask, {"shape": "ellipse", "feather": 4.0})
        transform = editor.project.clip(group).effects[0].id
        editor.set_keyframe(group, transform, "rotation", 0, 0.0)
        editor.set_keyframe(group, transform, "rotation", 2000, 10.0)
        project = reopen(editor.project)
        self.assertEqual(project.clip(path).parent_id, group)
        output = engine.render_project(project, self.root / "acceptance-b.mp4")
        self.assertAlmostEqual(decoded_seconds(output), 2.0, delta=.1)

    def test_acceptance_c_transition_with_motion_blur(self):
        editor = self.base()
        sources = [engine.probe_media(self.root / name) for name in ("a.mp4", "b.mp4")]
        for source in sources:
            editor.add_source(source)
        editor.project  # noqa: B018
        out = editor.add_clip(sources[0].id, "v1", 0, 1000, 1000)
        inc = editor.add_clip(sources[1].id, "v1", 1000, 1000, 1000)
        editor.add_transition(out, inc, "push_left", 600)
        editor.set_motion_blur(2, 180)
        project = reopen(editor.project)
        self.assertEqual(project.motion_blur_samples, 2)
        output = engine.render_project(project, self.root / "acceptance-c.mp4")
        self.assertAlmostEqual(decoded_seconds(output), project.duration_ms / 1000, delta=.1)


if __name__ == "__main__":
    unittest.main()
