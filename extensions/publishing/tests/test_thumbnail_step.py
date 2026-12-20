"""The Publish composer's thumbnail step (Phase E rank 21; thumbnail_composer in the core): three variants made from
the video's own frames beside the export, never from a time where a generated Asset Hub picture shows; the owner's
choice goes up with the YouTube upload (thumbnails.set gets that very picture) and, with "Upload all three for
Test & Compare", the approval lists the YouTube Studio line (the API cannot start a test); the step's box in the
panel makes, shows and chooses them.

No network: the fake transport; the api is test_publishing's stand-in whose frames are synthetic pictures; a
stand-in person model (no model file on this PC is used)."""

from __future__ import annotations

from pathlib import Path
import tempfile
import threading
import unittest

from . import test_publishing as base
from .test_publishing import FakeAPI, host_editor

publishing = base.publishing
platforms = publishing.platforms
PublishError = publishing.PublishError
Response = platforms.Response
DISC = (420, 430)


_MEDIA_DIR = tempfile.TemporaryDirectory(prefix="publishing-thumbnail-media-")


def setUpModule():
    """This module's own export stand-in (test_publishing's is removed with its module)."""
    import subprocess
    from media_engine import discover_tools
    ffmpeg, _ffprobe = discover_tools()
    path = Path(_MEDIA_DIR.name) / "loud.mp4"
    subprocess.run([ffmpeg, "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=160x90:r=10:d=32",
                    "-f", "lavfi", "-i", "sine=frequency=1000:sample_rate=48000:duration=32", "-af", "volume=7dB",
                    "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k",
                    "-shortest", str(path)], check=True, capture_output=True, timeout=120,
                   creationflags=base._NO_WINDOW)
    base.MEDIA["loud"] = path


def tearDownModule():
    _MEDIA_DIR.cleanup()


class Disc:
    """A stand-in person model: the red disc of every frame is the person."""
    def __init__(self, *_args):
        pass

    def mask(self, picture):
        import cv2
        import numpy as np
        mask = np.zeros(picture.shape[:2], np.float32)
        scale = picture.shape[1] / 1280
        cv2.circle(mask, (round(DISC[0] * scale), round(DISC[1] * scale)), round(200 * scale), 1.0, -1)
        return mask


class FrameAPI(FakeAPI):
    """The stand-in api whose frames are real pictures: a red disc on a textured grey, sharper later in the video."""

    def frame(self, at_ms, out_png, height=720):
        import cv2
        import numpy as np
        self.frames.append((at_ms, height))
        width = round(height * 16 / 9)
        generator = np.random.default_rng(int(at_ms) % 997)
        picture = np.clip(120 + generator.normal(0, 30, (720, 1280, 3)), 0, 255).astype(np.uint8)
        cv2.circle(picture, DISC, 200, (40, 40, 220), -1)
        blur = max(0.0, 6.0 - at_ms / 4000)
        if blur:
            picture = cv2.GaussianBlur(picture, (0, 0), blur)
        picture = cv2.resize(picture, (width, height), interpolation=cv2.INTER_AREA)
        Path(out_png).parent.mkdir(parents=True, exist_ok=True)
        cv2.imwrite(str(out_png), picture)
        return Path(out_png)


class ThumbnailStepTests(unittest.TestCase):
    def setUp(self):
        publishing._ensure_gui()
        self.temporary = tempfile.TemporaryDirectory(prefix="publishing-thumbnails-")
        self.root = Path(self.temporary.name)
        self.api = FrameAPI(self.root, host_editor(), kit={"name": "Kit", "tags": ["cutroom"]})

    def tearDown(self):
        self.temporary.cleanup()

    def pub(self, routes=None):
        self.transport = platforms.FakeTransport(routes or {})
        pub = publishing.Publisher(self.api, self.transport)
        pub.thumbnail_segmenter_factory = Disc
        pub.thumbnail_person_model = self.root / "no-model.tflite"
        return pub

    def sign_in(self, pub):
        youtube = pub.platform("youtube")
        youtube.set_client("client", "secret")
        youtube._store_token("UCmain", {"access_token": "ACCESS-1", "refresh_token": "R", "expires_at": 4e9})
        youtube._save_accounts([{"id": "UCmain", "title": "Main channel", "long_uploads": "allowed"}])

    def test_three_variants_beside_the_export_and_the_choice_goes_up_with_the_video(self):
        pub = self.pub({("POST", "/upload/youtube/v3/videos"): Response(200, {"Location": "https://up.example/s"}),
                        ("PUT", "up.example/s"): Response(200, body={"id": "v1"}),
                        ("POST", "/thumbnails/set"): Response(200)})
        self.sign_in(pub)
        package = pub.prepare("youtube", {"title": "How I edit a long talk quickly | My Channel"})
        pub.export(package["id"])
        plan = pub.thumbnail_plan(package["id"])
        self.assertEqual(plan["title"], "How I edit a long")
        self.assertEqual(plan["shape"], "landscape")
        exports = self.api.data_dir / "exports"
        self.assertEqual(Path(plan["folder"]), exports, "beside the export")
        variants = pub.make_thumbnails(plan)
        self.assertEqual([item["label"] for item in variants], ["A", "B", "C"])
        self.assertEqual(len({item["ms"] for item in variants}), 3, "three different frames")
        for item in variants:
            self.assertEqual(Path(item["path"]).parent, exports)
            self.assertEqual(Path(item["path"]).name, f"{package['id']}-thumbnail-{item['label']}.png")
            self.assertLessEqual(Path(item["path"]).stat().st_size, platforms.YOUTUBE_RULES["thumbnail_bytes"])
        self.assertTrue(variants[0]["subject"], "the subject is cut out")
        self.assertEqual(len(self.api.frames), publishing.Publisher.THUMBNAIL_CANDIDATES, "the candidates rendered")
        stored = pub.store().get(package["id"])
        self.assertEqual([item["label"] for item in stored["thumbnail_variants"]], ["A", "B", "C"])
        with self.assertRaises(PublishError):
            pub.choose_thumbnail(package["id"], "D")
        chosen = pub.choose_thumbnail(package["id"], "B", test_compare=True)
        self.assertEqual(chosen["thumbnail_path"], variants[1]["path"])
        lines = [item for item in chosen["findings"] if item.get("id") == publishing.TEST_COMPARE_ID]
        self.assertEqual(len(lines), 1)
        self.assertTrue(lines[0]["reminder"] and lines[0]["ok"], "a checklist line, never blocking")
        self.assertIn("Test & Compare", lines[0]["message"])
        self.assertIn(Path(variants[2]["path"]).name, lines[0]["message"])
        findings = pub.check(package["id"])
        self.assertEqual(sum(item.get("id") == publishing.TEST_COMPARE_ID for item in findings), 1,
                         "the checks keep the line once")
        pub.publish(package["id"], upload_anyway=["spelling:wacthing"], reuse_export=True)
        sent = self.transport.made("POST", "/thumbnails/set")
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0]["data"], Path(variants[1]["path"]).read_bytes(), "B goes up with the video")
        pub.remove(package["id"])
        self.assertFalse(any(exports.glob(f"{package['id']}-thumbnail-*")), "removed with the package")

    def test_without_test_compare_there_is_no_studio_line_and_other_platforms_follow_the_shape(self):
        pub = self.pub()
        youtube = pub.prepare("youtube", {"title": "Patience in hardship"})
        tiktok = pub.prepare("tiktok", {"title": "Patience in hardship"})
        plan = pub.thumbnail_plan(youtube["id"], "Sabr")
        self.assertEqual(Path(plan["folder"]), self.api.data_dir / "thumbnails", "no export yet")
        variants = pub.make_thumbnails(plan)
        self.assertEqual({item["title"] for item in variants}, {"Sabr"}, "the owner's text")
        chosen = pub.choose_thumbnail(youtube["id"], "C", others=[tiktok["id"]])
        self.assertFalse(any(item.get("id") == publishing.TEST_COMPARE_ID for item in chosen["findings"]))
        other = pub.store().get(tiktok["id"])
        self.assertEqual(other["thumbnail_path"], variants[2]["path"])
        self.assertEqual(other["thumbnail_ms"], variants[2]["ms"], "TikTok's cover takes the frame's time")
        self.assertFalse(other.get("thumbnail_test"))

    def test_frames_with_a_generated_picture_are_never_used(self):
        pub = self.pub()
        package = pub.prepare("youtube", {"title": "Own frames only"})
        plan = pub.thumbnail_plan(package["id"])
        duration = plan["duration_ms"]
        plan["generated"] = [[0, duration // 2]]
        times = pub.thumbnail_times(plan)
        self.assertTrue(times and all(ms >= duration // 2 for ms in times), times)
        plan["generated"] = [[0, duration]]
        with self.assertRaises(PublishError) as caught:
            pub.thumbnail_times(plan)
        self.assertIn("own frames", str(caught.exception))
        project = self.api.editor.project
        clip = next(item for item in project.clips if not item.is_group)
        source = next(item for item in project.sources if item.id == clip.source_id)
        ident = "0123456789abcdef0123456789abcdef"
        source.path = str(Path(f"C:/data/library/images/{ident}.png"))
        spans = publishing.generated_spans(project, {ident: {"licence": "Generated"}})
        self.assertIn([int(clip.start_ms), int(clip.start_ms + clip.duration_ms)], spans)
        self.assertEqual(publishing.generated_spans(project, {}), [])

    def test_the_panel_box_makes_shows_and_chooses(self):
        release_panel = base.load_module("release_panel")
        pub = self.pub()
        package = pub.prepare("youtube", {"title": "How I edit a long talk"})
        said = []

        class Panel:
            def _say(self, text, host=True):
                said.append(text)

            def _run_long(self, label, call, done, failed=None, cancelled=""):
                try:
                    result = call(lambda *values: None, threading.Event())
                except Exception as error:  # noqa: BLE001 - the panel shows it
                    (failed or said.append)(str(error))
                    return
                done(result)

        class Releases:
            pass
        holder = type("Holder", (), {})()
        holder.panel, holder.releases = Panel(), Releases()
        holder.releases.pub = pub
        holder.open_external = lambda url: said.append(url.toLocalFile())
        box = release_panel.ThumbnailBox(holder)
        box.show_release([{"platform": "youtube", "package_id": package["id"], "title": package["title"]}])
        self.assertEqual(box.title_edit.text(), "How I edit a long", "five words of the video's title")
        self.assertFalse(box.use_button.isEnabled(), "nothing to choose before they are made")
        box.title_edit.setText("Edit a talk")
        box.make()
        self.assertTrue(box.use_button.isEnabled(), said)
        self.assertEqual([label for label, widgets in box.choices.items() if widgets["button"].isEnabled()],
                         ["A", "B", "C"])
        self.assertFalse(box.choices["A"]["picture"].pixmap().isNull(), "the picture is shown")
        self.assertIn("A:", box.choices["A"]["words"].text())
        box.choices["C"]["button"].setChecked(True)
        box.test_compare.setChecked(True)
        self.assertTrue(box.choose())
        self.assertIn("Test & Compare", box.note.text())
        stored = pub.store().get(package["id"])
        self.assertEqual(stored["thumbnail_label"], "C")
        box.show_release([{"platform": "youtube", "package_id": package["id"], "title": package["title"]}])
        self.assertTrue(box.choices["C"]["button"].isChecked(), "the choice is shown again")
        self.assertTrue(box.test_compare.isChecked())
        self.assertEqual(box.title_edit.text(), "Edit a talk")
        box.open_folder()
        self.assertEqual(Path(said[-1]), self.api.data_dir / "thumbnails")


if __name__ == "__main__":
    unittest.main()
